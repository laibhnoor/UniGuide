from app.rag.validation import (
    canonicalize,
    drop_unverified,
    normalize,
    quote_in_passage,
    renumber,
    split_units,
    validate,
)

P1 = "Probation. A student will be placed on probation if the CGPA is less than 3.00 but greater than or equal to 2.00."
P2 = "Attendance. A student is not allowed to appear in the final examination if attendance is less than 75%."
PASSAGES = {1: P1, 2: P2}


def test_canonicalize_moves_markers_before_punctuation_and_merges_clusters():
    assert canonicalize("Rule applies. [1] Next one. [2] [3]") == "Rule applies [1]. Next one [2][3]."
    assert canonicalize("Already fine [1][2].") == "Already fine [1][2]."
    assert canonicalize("Line one [1].\n- Item two. [2]") == "Line one [1].\n- Item two [2]."
    assert canonicalize("No markers here.") == "No markers here."


def test_normalize_ignores_case_whitespace_and_curly_quotes():
    assert normalize("Student’s  CGPA\n is") == "student's cgpa is"
    assert quote_in_passage("student’s", "The Student's work") is False  # too short to count as evidence
    assert quote_in_passage("CGPA is less than 3.00 but greater", P1)
    assert not quote_in_passage("CGPA is less than 1.00 but greater", P1)  # one changed number -> rejected


def test_valid_answer_passes():
    ans = "A student is placed on probation when the CGPA is below 3.00 but at least 2.00 [1]."
    ev = [{"n": 1, "quote": "CGPA is less than 3.00 but greater than or equal to 2.00"}]
    r = validate(ans, ev, PASSAGES)
    assert r.ok and r.cited == [1] and r.problems() == []


def test_invalid_marker_detected():
    r = validate("Probation applies below the threshold of 3.00 [7].", [], PASSAGES)
    assert r.invalid_markers == [7] and not r.ok
    assert any("do not exist" in p for p in r.problems())


def test_fabricated_quote_means_citation_is_unsupported():
    ans = "Students need 90 percent attendance to sit exams [2]."
    r = validate(ans, [{"n": 2, "quote": "students need ninety percent attendance always"}], PASSAGES)
    assert r.unsupported == [2] and not r.ok


def test_quote_must_come_from_the_cited_passage_not_another():
    ans = "Probation is based on attendance in the final exam [1]."
    r = validate(ans, [{"n": 1, "quote": "attendance is less than 75%"}], PASSAGES)  # quote lives in passage 2
    assert r.unsupported == [1]


def test_uncited_claim_sentences_flagged_but_headings_allowed():
    ans = "NUST (UG):\nProbation applies when CGPA is low [1].\nStudents also lose all their scholarships immediately."
    ev = [{"n": 1, "quote": "CGPA is less than 3.00 but greater than or equal to 2.00"}]
    r = validate(ans, ev, PASSAGES)
    assert r.uncited_sentences == ["Students also lose all their scholarships immediately."]
    assert not r.ok


def test_no_citations_at_all_is_not_ok():
    r = validate("Probation applies when CGPA is below three point zero.", [], PASSAGES)
    assert not r.ok and not r.cited


def test_malformed_evidence_entries_are_ignored_not_crashing():
    r = validate("Rule text with enough words here [1].", [{"n": "x"}, {"quote": "q"}, None, {"n": 1}], PASSAGES)  # type: ignore[list-item]
    assert r.verified_quotes == {} and r.unsupported == [1]


def test_drop_unverified_keeps_only_supported_sentences():
    ans = "Probation applies when CGPA is low [1].\nStudents lose everything at once [2].\nMade up claim with no source at all."
    ev = [{"n": 1, "quote": "CGPA is less than 3.00 but greater than or equal to 2.00"}]
    r = validate(ans, ev, PASSAGES)
    assert drop_unverified(r) == "Probation applies when CGPA is low [1]."


def test_drop_unverified_can_leave_nothing():
    r = validate("Unsupported statement about hostels and fees [1].", [], PASSAGES)
    assert drop_unverified(r) == ""


def test_renumber_follows_order_of_first_citation_and_removes_unknown():
    assert renumber("A [5] and B [2] and again [5].", [5, 2]) == "A [1] and B [2] and again [1]."
    assert renumber("Stray [9].", [1]) == "Stray ."


def test_split_units_handles_sentences_and_bullets():
    units = split_units("First sentence here [1]. Second sentence there [2].\n- Bullet point text [3].")
    assert units == ["First sentence here [1].", "Second sentence there [2].", "- Bullet point text [3]."]


# ---- numeric grounding: a correct citation next to a WRONG number must not pass

NUM_PASSAGES = {1: "The minimum is 15 and the maximum is 18 credit hours; CGPA below 2.00 means probation."}
NUM_EV = [{"n": 1, "quote": "minimum is 15 and the maximum is 18 credit hours"}]


def test_numbers_that_appear_in_the_cited_passage_are_accepted():
    r = validate("Students take between 15 and 18 credit hours per semester [1].", NUM_EV, NUM_PASSAGES)
    assert r.ok and r.ungrounded == []


def test_wrong_number_next_to_a_valid_citation_is_rejected():
    r = validate("Students take between 15 and 21 credit hours per semester [1].", NUM_EV, NUM_PASSAGES)
    assert not r.ok and len(r.ungrounded) == 1
    assert any("numbers" in p for p in r.problems())
    assert drop_unverified(r) == ""  # the whole sentence is dropped, not patched


def test_number_must_match_whole_token_not_a_substring():
    # "2" occurs inside "2.00" but is a different number; "1" occurs inside "15".
    assert validate("Probation applies below a CGPA of 2 [1].", [{"n": 1, "quote": "CGPA below 2.00 means probation"}], NUM_PASSAGES).ungrounded
    assert validate("There is 1 rule here for credit hours [1].", NUM_EV, NUM_PASSAGES).ungrounded
    assert not validate("Probation applies below a CGPA of 2.00 [1].", [{"n": 1, "quote": "CGPA below 2.00 means probation"}], NUM_PASSAGES).ungrounded


def test_number_must_be_in_the_passage_that_sentence_cites():
    passages = {1: "Attendance below 75 percent bars the exam sitting.", 2: "Probation applies when CGPA is under 2.00 overall."}
    ev = [{"n": 1, "quote": "Attendance below 75 percent bars"}, {"n": 2, "quote": "CGPA is under 2.00 overall"}]
    r = validate("Probation applies below 75 percent attendance overall [2].", ev, passages)  # 75 is in passage 1, not 2
    assert r.ungrounded
    assert not validate("Attendance below 75 percent bars the exam [1].", ev, passages).ungrounded


def test_citation_digits_and_headings_are_not_treated_as_claimed_numbers():
    r = validate("NUST (UG):\nStudents take between 15 and 18 credit hours per semester [1].", NUM_EV, NUM_PASSAGES)
    assert r.ok


def test_quote_not_found_in_its_passage_is_a_hard_failure_even_if_another_quote_verifies():
    """Seen with the real model: it asserted 'Head (1x Senior Faculty)' with a quote that was not in the passage,
    while another quote for the same passage verified. That must trigger repair, not slip through."""
    passages = {1: "(2) 2 x Faculty Members (3) 1 x F3H (Co-opted member when a female student agrees)"}
    ev = [{"n": 1, "quote": "Head (1x Senior Faculty)"}, {"n": 1, "quote": "2 x Faculty Members"}]
    r = validate("The committee has a Head and 2 x Faculty Members and a co-opted member [1].", ev, passages)
    assert r.bad_quotes == [(1, "Head (1x Senior Faculty)")] and not r.ok
    assert any("word-for-word" in p for p in r.problems())


def test_quote_naming_a_nonexistent_passage_is_ignored_by_the_quote_rule():
    r = validate("Probation applies below a 2.00 CGPA [1].", [{"n": 9, "quote": "anything at all here"}] + [{"n": 1, "quote": "CGPA is less than 3.00 but greater than or equal to 2.00"}], PASSAGES)
    assert r.bad_quotes == [] and r.ok


def test_numbers_from_the_location_label_are_allowed_but_page_numbers_are_not():
    body = {1: "The minimum is 15 and the maximum is 18 credit hours per regular semester."}
    label = {1: "NUST UG Handbook, Fall 2026 entry, Chapter 2: Scheme of Studies, Para 26. Credit Hours\n" + body[1]}
    ev = [{"n": 1, "quote": "minimum is 15 and the maximum is 18 credit hours"}]
    cited = "Chapter 2 (Para 26): students take between 15 and 18 credit hours [1]."
    assert validate(cited, ev, body).ungrounded  # without the label, '2' and '26' look invented
    r = validate(cited, ev, body, number_context=label)
    assert r.ok and not r.ungrounded
    # A genuinely wrong number is still rejected even with the label as context.
    assert validate("Chapter 2 (Para 26): students take up to 21 credit hours [1].", ev, body, number_context=label).ungrounded
    # Quotes are still checked against the body only (a quote that exists only in the label is rejected).
    assert validate("Chapter 2 rules apply for the credit hours [1].", [{"n": 1, "quote": "Scheme of Studies, Para 26"}], body, number_context=label).bad_quotes
