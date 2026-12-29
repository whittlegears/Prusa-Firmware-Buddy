import pytest

from asyncfab.errors import InstrumentBusy, InstrumentError
from asyncfab.transports.marlin_ack_link import AckLink
from asyncfab.transports.marlin_token_link import SerialLink
from asyncfab.transports.metrics import parse_datagram, summarize
from conftest import FakePort


def test_token_link_does_not_queue_behind_an_unfinished_command():
    received, held = [], []

    def firmware(line):
        received.append(line)
        if line == "G28":
            held.append(True)
        if held:
            return ["echo:busy: processing"]
        return [line[5:]] if line.startswith("M118 ") else ["ok"]

    link = SerialLink("sim", opener=lambda _: FakePort(firmware))
    link.resync_timeout = 0.1
    with pytest.raises(InstrumentBusy, match="G28"):
        link.command("G28", timeout=0.1)
    with pytest.raises(InstrumentBusy):
        link.command("G29")
    assert "G29" not in received


def test_token_link_asks_again_when_the_token_was_lost():
    seen = []

    def firmware(line):
        seen.append(line)
        if line.startswith("M118 "):
            # Lose the token of the second message once.
            return [] if len(seen) == 3 else [line[5:]]
        return ["answer", "ok"]

    link = SerialLink("sim", opener=lambda _: FakePort(firmware))
    link.silence_before_retry = 0.1
    assert link.command("M115", timeout=2) == ["answer"]


def test_ack_link_waits_for_a_late_answer_instead_of_mixing_them_up():
    port = FakePort(lambda line: [])
    link = AckLink("sim", 250000, opener=lambda *_: port)
    link.boot_seconds, link.resync_timeout = 0, 0.1
    link.open()
    with pytest.raises(InstrumentBusy):
        link.command("M104 S0", timeout=0.05)
    port._out += b"ok\n"
    port._firmware = lambda line: ["ok D:new"]
    assert link.command("M700", done="ok D:.*") == ["ok D:new"]


def test_ack_link_never_reconnects_by_itself():
    link = AckLink("sim", 250000, opener=pytest.fail)
    with pytest.raises(InstrumentError, match="on purpose"):
        link.command("M700")


def test_metrics():
    points = parse_datagram(
        b"<14>1 - 00:11 buddy - - - msg=1,tm=5,v=4 "
        b"volt_bed v=24.1 10\nfan,fan=print state=1i,pwm=200i 11\n"
        b"volt_bed v=23.9 12\nother v=1i 13\n")
    result = summarize(points, {"volt_bed", "fan"})
    assert result["volt_bed"]["v"] == {
        "latest": 23.9,
        "min": 23.9,
        "max": 24.1
    }
    assert result["fan[fan=print]"]["pwm"]["latest"] == 200
    assert "other" not in result
