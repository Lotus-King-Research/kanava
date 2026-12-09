from kanava.case_folding import cased, fold, matcher


def test_folding_keeps_every_character_in_place():
    (
        """#404: folding lowercases one character for one, so a match in folded text is the same span of """
        "the original."
    )
    for text in ['Primordial wisdom is PRESENT.', 'İstanbul ẞ ΣΑΣ', '𐐀 Deseret', 'Ꭰ Ǆ ǅ']:
        assert len(fold(text)) == len(text)
    assert fold('Primordial WISDOM') == 'primordial wisdom'
    # A character whose lowercase is longer stays as it is.
    assert fold('İ') == 'İ'


def test_tibetan_is_never_changed():
    tibetan = 'ཡེ་ཤེས་ཡོད་དོ། །བོད༌'
    assert fold(tibetan) == tibetan
    assert not cased(tibetan) and matcher(tibetan) == (tibetan, str)
    assert cased('Present') and matcher('PRESENT') == ('present', fold)
