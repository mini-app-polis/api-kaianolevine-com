"""Whether a duplicate report left a root's open groups exactly as they were
(routers/library_duplicates.unchanged, which decides the errors-channel
warning)."""

from __future__ import annotations

from types import SimpleNamespace

from kaianolevine_api.routers.library_duplicates import snapshot, unchanged


def _file(
    drive_file_id: str,
    *,
    kept_on_purpose: bool = False,
    why_kept: str | None = None,
    bitrate_kbps: int | None = 320,
) -> SimpleNamespace:
    return SimpleNamespace(
        drive_file_id=drive_file_id,
        kept_on_purpose=kept_on_purpose,
        why_kept=why_kept,
        bitrate_kbps=bitrate_kbps,
    )


def _groups(**groups: list[SimpleNamespace]) -> dict:
    return {
        key: snapshot(["same_title_artist"], files) for key, files in groups.items()
    }


def test_the_same_groups_in_another_order_are_unchanged() -> None:
    before = _groups(k1=[_file("a"), _file("b")], k2=[_file("c"), _file("d")])
    after = _groups(k2=[_file("d"), _file("c")], k1=[_file("b"), _file("a")])

    assert unchanged(before, after)


def test_a_group_added_or_dropped_is_a_change() -> None:
    one = _groups(k1=[_file("a"), _file("b")])
    two = _groups(k1=[_file("a"), _file("b")], k2=[_file("c"), _file("d")])

    assert not unchanged(one, two)
    assert not unchanged(two, one)


def test_a_file_added_or_its_values_changed_is_a_change() -> None:
    before = _groups(k1=[_file("a"), _file("b")])

    assert not unchanged(before, _groups(k1=[_file("a"), _file("b"), _file("c")]))
    assert not unchanged(before, _groups(k1=[_file("a"), _file("b", bitrate_kbps=128)]))
    assert not unchanged(
        before,
        _groups(k1=[_file("a"), _file("b", kept_on_purpose=True, why_kept="Edit")]),
    )


def test_a_reason_changed_is_a_change() -> None:
    files = [_file("a"), _file("b")]

    assert not unchanged(
        {"k1": snapshot(["same_title_artist"], files)},
        {"k1": snapshot(["same_catalog_id"], files)},
    )


def test_no_groups_before_or_after_is_not_a_rewrite() -> None:
    assert not unchanged({}, {})
