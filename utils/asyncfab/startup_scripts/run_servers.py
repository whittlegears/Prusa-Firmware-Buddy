#!/usr/bin/env python3
"""Start the Tango database and one device server per machine in the config."""

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import tango
import yaml

PROJECT_DIR = Path(__file__).resolve().parents[1]
STARTUP_SECONDS = 60


def load_config(path: Path) -> dict:
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for section in ("tango", "devices"):
        if not config.get(section):
            raise SystemExit(f"{path}: section '{section}' is missing")
    return config


def device_name(key: str) -> str:
    """'printer' and 'printer/left' are both valid keys."""
    family, _, member = key.partition("/")
    return f"asyncfab/{family}/{member or 'default'}"


def require_free_port(host: str, port: int) -> None:
    """A second start would unregister the machines of the first."""
    try:
        socket.create_connection((host, port), timeout=2).close()
    except OSError:
        return
    raise SystemExit(f"Something already runs on {host}:{port}. If it is an "
                     "earlier run_servers.py, stop that first.")


def interrupt(*_) -> None:
    raise KeyboardInterrupt


def wait_for(what: str, probe, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + STARTUP_SECONDS
    while True:
        try:
            return probe()
        except tango.DevFailed as e:
            if process.poll() is not None:
                raise SystemExit(f"{what} stopped while starting") from e
            if time.monotonic() > deadline:
                raise SystemExit(f"{what} did not start: {e.args[0].desc}")
            time.sleep(0.3)


def register(database: tango.Database, key: str, spec: dict) -> str:
    """Declare a device in the database and return its server instance name."""
    instance = key.replace("/", "_")
    info = tango.DbDevInfo()
    info.server = f"{spec['class_name']}/{instance}"
    info._class = spec["class_name"]
    info.name = device_name(key)
    database.add_device(info)
    # Drop values of earlier runs that are no longer in the config.
    old = list(database.get_device_property_list(info.name, "*"))
    if old:
        database.delete_device_property(info.name, old)
    database.put_device_property(info.name, {
        k: [str(v)]
        for k, v in (spec.get("properties") or {}).items()
    })
    return instance


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yaml", type=Path, required=True)
    config = load_config(parser.parse_args(argv).yaml)
    host, port = config["tango"]["host"], int(config["tango"]["port"])

    require_free_port(host, port)
    # Stop the device servers too when something else ends this script.
    signal.signal(signal.SIGTERM, interrupt)

    data_dir = PROJECT_DIR / ".tango"
    data_dir.mkdir(exist_ok=True)
    os.environ["TANGO_HOST"] = f"{host}:{port}"
    os.environ["PYTHONPATH"] = os.pathsep.join(
        filter(
            None,
            [str(PROJECT_DIR), os.environ.get("PYTHONPATH")]))

    processes: list[subprocess.Popen] = []
    try:
        processes.append(
            subprocess.Popen(
                [sys.executable, "-m", "tango.databaseds.database", "2"],
                cwd=data_dir))
        database = wait_for("The Tango database",
                            lambda: tango.Database(host, port), processes[0])
        # Forget the machines of earlier configs, so MCP does not offer them.
        for name in database.get_device_name("*", "*"):
            if name.startswith("asyncfab/"):
                database.delete_device(name)
        for key, spec in config["devices"].items():
            instance = register(database, key, spec)
            process = subprocess.Popen(
                [sys.executable, "-m", spec["module_name"], instance],
                cwd=data_dir)
            processes.append(process)
            proxy = wait_for(key,
                             lambda k=key: _running(device_name(k)),
                             process)
            print(f"{key}: {proxy.status()}", flush=True)
        print("Ready. Press Ctrl+C to stop.", flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        raise SystemExit("A server stopped unexpectedly.")
    except KeyboardInterrupt:
        pass
    finally:
        for process in reversed(processes):
            process.terminate()
        for process in processes:
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()


def _running(name: str) -> tango.DeviceProxy:
    proxy = tango.DeviceProxy(name)
    proxy.ping()
    return proxy


if __name__ == "__main__":
    main()
