"""One rule for names reaches every model that writes or judges English."""

from kanava import pipeline, review_prompt, translation


def test_every_translation_and_review_prompt_carries_the_name_rule():
    rule = translation.NAME_RULE
    assert rule in translation.TRANSLATION_INSTRUCTIONS
    assert rule in translation.TRANSLATION_INSTRUCTIONS + translation.FIX_INSTRUCTIONS
    assert rule in pipeline.REVIEW_PROMPT
    assert rule in review_prompt.INSTRUCTIONS


def test_the_rule_names_both_forms_and_the_mixed_case():
    rule = translation.NAME_RULE
    # Transliterated Sanskrit stays Sanskrit, in plain letters.
    assert 'ཧེ་རུ་ཀ' in rule and 'Heruka' in rule
    assert 'without diacritics' in rule and 'Manjushri' in rule
    # A Tibetan name, and a name mixing Tibetan words with a Sanskrit element, stays Tibetan.
    assert 'ཀུན་ཏུ་བཟང་པོ Küntuzangpo' in rule
    assert 'རྡོ་རྗེ་འཆང Dorje Chang' in rule
    assert 'པདྨ་འབྱུང་གནས Pema Jungne' in rule
    assert 'Samantabhadra' not in rule and 'Vajradhara' not in rule
