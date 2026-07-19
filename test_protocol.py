"""Protocol encode/decode checks (no hardware required)."""

from lock_board_config.protocol import (
    Cmd,
    GprsConfig,
    build_frame,
    parse_frame,
    query_mode,
    response_ok,
    xor_checksum,
)


def test_empty_c0():
    frame = build_frame(Cmd.QUERY_MODE)
    assert frame == bytes.fromhex("a504c061")
    assert parse_frame(frame) == (Cmd.QUERY_MODE, b"")


def test_c0_mode_byte():
    # Live board reply shape: status=0, mode=1
    assert query_mode(bytes.fromhex("00010100")) == 1
    assert query_mode(bytes.fromhex("01010000")) is None


def test_gprs_roundtrip_write_body():
    cfg = GprsConfig("AY000001", "WKLY", 0, "10.0.0.1", 8585)
    payload = cfg.to_payload()
    frame = build_frame(Cmd.GPRS_WRITE, payload)
    assert frame[0] == 0xA5
    assert xor_checksum(frame[:-1]) == frame[-1]
    cmd, pl = parse_frame(frame)
    assert cmd == Cmd.GPRS_WRITE
    back = GprsConfig.from_payload(pl)  # write body has no status prefix
    assert back.board_id == "AY000001"
    assert back.protocol_header == "WKLY"
    assert back.server_address == "10.0.0.1"
    assert back.server_port == 8585


def test_gprs_read_with_status_prefix():
    # Captured from live board C2 reply (status + fields)
    raw = bytes.fromhex("004159303030303031574b4c59013131382e38392e35352e36383a303835383500")
    assert response_ok(raw)
    cfg = GprsConfig.from_payload(raw)
    assert cfg.board_id == "AY000001"
    assert cfg.protocol_header == "WKLY"
    assert cfg.lock_type == 1
    assert cfg.server_address == "118.89.55.68"
    assert cfg.server_port == 8585


if __name__ == "__main__":
    test_empty_c0()
    test_c0_mode_byte()
    test_gprs_roundtrip_write_body()
    test_gprs_read_with_status_prefix()
    print("all protocol tests passed")
