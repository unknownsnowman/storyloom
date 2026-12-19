from wenmo.writing.book_character_arcs import rank_characters


def test_rank_merges_translated_names_and_counts_nonoverlapping_mentions():
    records = [
        {"title": "歇洛克·福尔摩斯", "aliases": ["福尔摩斯先生"]},
        {"title": "夏洛克·福尔摩斯", "aliases": ["福尔摩斯"]},
        {"title": "福尔摩斯", "aliases": ["歇洛克·福尔摩斯"]},
        {"title": "华生医生", "aliases": []},
    ]
    text = ("歇洛克·福尔摩斯，夏洛克·福尔摩斯，福尔摩斯先生。" * 10) + ("华生医生。" * 29)
    selected = rank_characters(records, iter([text]))
    assert [role["title"] for role in selected] == ["歇洛克·福尔摩斯"]
    assert "夏洛克·福尔摩斯" in selected[0]["aliases"]
    assert rank_characters(records, iter([text.removeprefix("歇洛克·福尔摩斯，")])) == []


def test_rank_keeps_at_most_eight_roles_and_ignores_ambiguous_surname():
    records = [
        {"title": name, "aliases": []}
        for name in ["艾达·罗森", "贝拉·罗森", *(f"代号{letter}" for letter in "ABCDEFGHI")]
    ]
    text = "罗森。" * 100 + "".join((record["title"] + "。") * 30 for record in records[2:])
    selected = rank_characters(records, iter([text]))
    assert [role["title"] for role in selected] == [f"代号{letter}" for letter in "ABCDEFGH"]
