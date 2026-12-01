from scripts import journal


def test_add_search_list_show(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("REDSTONE_JOURNAL", str(tmp_path / "j.db"))
    journal.main(["add", "--target", "adder", "--idea", "share torch as carry", "--result", "fail",
                  "--why", "torch burns out under load", "--tags", "torch"])
    journal.main(["add", "--target", "latch", "--idea", "comparator loop", "--result", "pass", "--why", "ok"])
    capsys.readouterr()
    journal.main(["search", "burns"])
    out = capsys.readouterr().out
    assert "[FAIL] adder" in out and "burns out" in out and "latch" not in out
    journal.main(["list", "--target", "latch"])
    assert "comparator" in capsys.readouterr().out
    journal.main(["show", "1"])
    assert "target: adder" in capsys.readouterr().out
