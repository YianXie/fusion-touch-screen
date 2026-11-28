from touch.config import Config, load_config, save_config


def test_missing_file_gives_defaults(tmp_path):
    assert load_config(str(tmp_path / "nope.json")) == Config()


def test_round_trip(tmp_path):
    p = str(tmp_path / "settings.json")
    cfg = Config(enabled=False, orbit_speed=2.0, pan_speed=1.2, zoom_speed=1.8, pan_invert=True)
    save_config(cfg, p)
    assert load_config(p) == cfg


def test_unknown_keys_ignored(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"orbit_speed": 2.5, "banana": 3}')
    assert load_config(str(p)) == Config(orbit_speed=2.5)


def test_invalid_values_fall_back_per_key(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"orbit_speed": "fast", "pan_speed": -2, "zoom_speed": 2.0, "enabled": false}')
    cfg = load_config(str(p))
    assert cfg.orbit_speed == 1.5 and cfg.pan_speed == 1.5
    assert cfg.zoom_speed == 2.0 and cfg.enabled is False


def test_bool_is_not_accepted_as_number_and_number_not_as_bool(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"orbit_speed": true, "pan_invert": 1}')
    cfg = load_config(str(p))
    assert cfg.orbit_speed == 1.5 and cfg.pan_invert is False


def test_corrupt_json_gives_defaults(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{not json")
    assert load_config(str(p)) == Config()


def test_non_object_json_gives_defaults(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("[1, 2]")
    assert load_config(str(p)) == Config()


def test_non_finite_numbers_fall_back(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"orbit_speed": Infinity, "pan_speed": NaN, "zoom_speed": -Infinity}')
    assert load_config(str(p)) == Config()
