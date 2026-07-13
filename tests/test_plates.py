import pytest

from lumiolpr.plates import InvalidPlate, PlateStore, conform, levenshtein, normalize

LB = r"^[ABJMNSTZ]\d{1,7}$"


def test_normalize():
    assert normalize(" m-123 456 ") == "M123456"


class TestConform:
    def test_already_valid_is_untouched(self):
        assert conform("M123456", LB) == "M123456"

    def test_letter_misread_in_digits(self):
        # OCR read S where a 5 was; digit tail gets forced to digits
        assert conform("M1234S6", LB) == "M123456"

    def test_digit_misread_as_region_letter(self):
        # OCR read 8 where the region letter B was
        assert conform("8123456", LB) == "B123456"

    def test_unfixable_returns_input(self):
        assert conform("XYZ", LB) == "XYZ"

    def test_no_pattern_is_noop(self):
        assert conform("O0O0", None) == "O0O0"


def test_levenshtein():
    assert levenshtein("M123456", "M123456") == 0
    assert levenshtein("M123456", "M12345") == 1
    assert levenshtein("M123456", "N123456") == 1
    assert levenshtein("ABC", "XYZ") == 3


@pytest.fixture
def store(tmp_path):
    return PlateStore(tmp_path / "plates.yaml", fuzzy_distance=1)


class TestPlateStore:
    def test_add_normalizes_and_persists(self, store):
        assert store.add("m-123456", "Anthony") == "M123456"
        reloaded = PlateStore(store.path)
        assert reloaded.all()["M123456"]["owner"] == "Anthony"

    def test_add_rejects_garbage(self, store):
        with pytest.raises(InvalidPlate):
            store.add("!!!")
        with pytest.raises(InvalidPlate):
            store.add("A" * 11)

    def test_remove(self, store):
        store.add("M123456", "A")
        assert store.remove("m 123456") is True
        assert store.remove("M123456") is False
        assert store.all() == {}

    def test_exact_and_fuzzy_match(self, store):
        store.add("M123456", "Anthony")
        assert store.match("M123456") == ("M123456", "Anthony")
        assert store.match("M12345") == ("M123456", "Anthony")   # 1 char off
        assert store.match("M999999") is None                     # too different

    def test_hot_reload_on_file_change(self, store, tmp_path):
        store.add("M123456", "Anthony")
        # simulate a hand edit
        p = store.path
        p.write_text("plates:\n  B98765:\n    owner: Rita\n")
        import os
        os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 10_000_000))
        assert store.reload_if_changed() is True
        assert "B98765" in store.all()
        assert "M123456" not in store.all()
        assert store.reload_if_changed() is False

    def test_short_owner_string_format_supported(self, tmp_path):
        p = tmp_path / "plates.yaml"
        p.write_text("plates:\n  M123456: Anthony\n")
        store = PlateStore(p)
        assert store.match("M123456") == ("M123456", "Anthony")

    def test_missing_file_is_empty_store(self, tmp_path):
        store = PlateStore(tmp_path / "nope.yaml")
        assert store.all() == {}
