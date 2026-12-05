from translate_novel import (
    _find_missing_quote_indices,
    seed_discovered_from_glossary,
)


def test_detects_dropped_dialogue_quotes():
    source = ['"Are you lost?" he asked.', 'Normal paragraph.']
    translated = ["¿Estás perdido? —preguntó.", "Párrafo normal."]
    assert _find_missing_quote_indices(source, translated) == [0]


def test_preserved_quotes_are_not_flagged():
    source = ['"Are you lost?" he asked.', "She thought, 'What is this?'"]
    translated = ['"¿Estás perdido?" preguntó.', "Pensó: '¿Qué es esto?'"]
    assert _find_missing_quote_indices(source, translated) == []


def test_detects_dropped_thought_quotes():
    source = ["'What is this?'"]
    translated = ["¿Qué es esto?"]
    assert _find_missing_quote_indices(source, translated) == [0]


def test_seed_discovered_normalizes_es_field():
    glossary = {
        "discovered_entities": {
            "Shadow God": {"es": "Dios de la Sombra", "kind": "Deity", "gender": "masculino"},
            "Bloodbane": {"spanish": "Hielasangre", "kind": "poison", "gender": "masculino"},
            "Known": {"es": "Conocido", "kind": "person", "gender": "masculino"},
        }
    }
    context_state = {
        "discovered_entities": {
            "Known": {"spanish": "Conocido", "kind": "person", "gender": "masculino", "note": "keep"}
        }
    }

    seed_discovered_from_glossary(glossary, context_state)

    discovered = context_state["discovered_entities"]
    assert discovered["Shadow God"]["spanish"] == "Dios de la Sombra"
    assert discovered["Bloodbane"]["spanish"] == "Hielasangre"
    assert discovered["Known"]["note"] == "keep"
    assert len(discovered) == 3
