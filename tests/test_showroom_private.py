from redstone import library, showroom


def test_spec_path_specs_never_stand_on_main(tmp_path, monkeypatch):
    d = tmp_path / "door"
    d.mkdir()
    (d / "private_door_x.redstone.yaml").write_text("name: private_door_x\n")
    monkeypatch.setenv("REDSTONE_SPEC_PATH", str(tmp_path))
    assert showroom._misplaced("bigdoor", "private_door_x")
    assert not showroom._misplaced("bigdoor", "door_3x3_plane")
