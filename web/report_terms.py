"""The visit report's words for the user's own entries (#60, design PR 4): a small, hand-written,
deterministic dictionary, never a model's translation.

The record keeps what the user typed ("penicillin", "Cetirizine", "Tension-type headache"); the
sheet is printed in the doctor's language. A term is put into the sheet's language only when this
dictionary knows it for certain:
- a diagnosis by its ICD-10 code: the code's title (English as in the WHO's ICD-10, Spanish as in
  Spain's CIE-10-ES, Ukrainian as in the МКХ-10), so the doctor reads the classification's words,
  and the code is printed next to it; only when the name entered agrees with the code (one of its
  titles or common names), so a mistyped code never replaces the user's words;
- a medication by its active substance (INN), whatever language it was typed in;
- an allergen and a reaction by a short list of common ones.

Anything else is sent as entered with `translated: False`, and the sheet prints it in quotes with a
line saying such words are as the patient wrote them: never a silent half-English sheet, never a
guessed translation. The lists are deliberately short; a longer list is design PR 7 (CIE-10-ES).
"""
from __future__ import annotations

import re

# ICD-10 code → its title in each language
DIAGNOSES: dict[str, dict[str, str]] = {
    "E78.0": {"en": "Pure hypercholesterolaemia", "uk": "Чиста гіперхолестеринемія",
              "es": "Hipercolesterolemia pura"},
    "E78.5": {"en": "Hyperlipidaemia, unspecified", "uk": "Гіперліпідемія, неуточнена",
              "es": "Hiperlipidemia, no especificada"},
    "E03.9": {"en": "Hypothyroidism, unspecified", "uk": "Гіпотиреоз, неуточнений",
              "es": "Hipotiroidismo, no especificado"},
    "E55.9": {"en": "Vitamin D deficiency, unspecified", "uk": "Недостатність вітаміну D, неуточнена",
              "es": "Deficiencia de vitamina D, no especificada"},
    "D50.9": {"en": "Iron deficiency anaemia, unspecified", "uk": "Залізодефіцитна анемія, неуточнена",
              "es": "Anemia por deficiencia de hierro, no especificada"},
    "G44.2": {"en": "Tension-type headache", "uk": "Головний біль напруженого типу",
              "es": "Cefalea de tipo tensional"},
    "I10": {"en": "Essential (primary) hypertension", "uk": "Есенціальна (первинна) гіпертензія",
            "es": "Hipertensión esencial (primaria)"},
    "J30.1": {"en": "Allergic rhinitis due to pollen",
              "uk": "Алергічний риніт, спричинений пилком рослин",
              "es": "Rinitis alérgica debida a polen"},
}

# the common names a diagnosis is entered under, besides its titles above, in any language: the
# title is printed only when the name entered is one of these (a typo in the code never swaps the
# diagnosis)
DIAGNOSIS_NAMES: dict[str, tuple[str, ...]] = {
    "E78.0": ("hypercholesterolemia", "hypercholesterolaemia", "pure hypercholesterolemia",
              "гіперхолестеринемія", "hipercolesterolemia"),
    "E78.5": ("hyperlipidemia", "hyperlipidaemia", "гіперліпідемія", "hiperlipidemia"),
    "E03.9": ("hypothyroidism", "гіпотиреоз", "hipotiroidismo"),
    "E55.9": ("vitamin d deficiency", "дефіцит вітаміну d", "недостатність вітаміну d",
              "deficiencia de vitamina d", "déficit de vitamina d"),
    "D50.9": ("iron deficiency anemia", "iron deficiency anaemia", "iron-deficiency anaemia",
              "iron-deficiency anemia", "залізодефіцитна анемія", "anemia ferropénica",
              "anemia por deficiencia de hierro"),
    "G44.2": ("tension-type headache", "tension headache", "головний біль напруги",
              "головний біль напруженого типу", "cefalea tensional"),
    "I10": ("hypertension", "essential hypertension", "primary hypertension",
            "arterial hypertension", "гіпертензія", "гіпертонія", "артеріальна гіпертензія",
            "есенціальна гіпертензія", "hipertensión", "hipertensión arterial",
            "hipertensión esencial"),
    "J30.1": ("allergic rhinitis due to pollen", "pollen allergy", "hay fever", "pollinosis",
              "поліноз", "алергічний риніт на пилок", "polinosis"),
}

# an active substance: its name in each language, and the spellings it may be typed in
MEDICATIONS: list[tuple[dict[str, str], tuple[str, ...]]] = [
    ({"en": "Paracetamol", "uk": "Парацетамол", "es": "Paracetamol"},
     ("paracetamol", "acetaminophen", "парацетамол")),
    ({"en": "Ibuprofen", "uk": "Ібупрофен", "es": "Ibuprofeno"}, ("ibuprofen", "ibuprofeno", "ібупрофен")),
    ({"en": "Acetylsalicylic acid", "uk": "Ацетилсаліцилова кислота", "es": "Ácido acetilsalicílico"},
     ("acetylsalicylic acid", "aspirin", "ácido acetilsalicílico", "ацетилсаліцилова кислота", "аспірин")),
    ({"en": "Cetirizine", "uk": "Цетиризин", "es": "Cetirizina"}, ("cetirizine", "cetirizina", "цетиризин")),
    ({"en": "Loratadine", "uk": "Лоратадин", "es": "Loratadina"}, ("loratadine", "loratadina", "лоратадин")),
    ({"en": "Desloratadine", "uk": "Дезлоратадин", "es": "Desloratadina"},
     ("desloratadine", "desloratadina", "дезлоратадин")),
    ({"en": "Atorvastatin", "uk": "Аторвастатин", "es": "Atorvastatina"},
     ("atorvastatin", "atorvastatina", "аторвастатин")),
    ({"en": "Rosuvastatin", "uk": "Розувастатин", "es": "Rosuvastatina"},
     ("rosuvastatin", "rosuvastatina", "розувастатин")),
    ({"en": "Simvastatin", "uk": "Симвастатин", "es": "Simvastatina"},
     ("simvastatin", "simvastatina", "симвастатин")),
    ({"en": "Metformin", "uk": "Метформін", "es": "Metformina"}, ("metformin", "metformina", "метформін")),
    ({"en": "Levothyroxine", "uk": "Левотироксин", "es": "Levotiroxina"},
     ("levothyroxine", "levotiroxina", "левотироксин", "l-thyroxine", "l-тироксин")),
    ({"en": "Omeprazole", "uk": "Омепразол", "es": "Omeprazol"}, ("omeprazole", "omeprazol", "омепразол")),
    ({"en": "Pantoprazole", "uk": "Пантопразол", "es": "Pantoprazol"},
     ("pantoprazole", "pantoprazol", "пантопразол")),
    ({"en": "Amlodipine", "uk": "Амлодипін", "es": "Amlodipino"}, ("amlodipine", "amlodipino", "амлодипін")),
    ({"en": "Enalapril", "uk": "Еналаприл", "es": "Enalapril"}, ("enalapril", "еналаприл")),
    ({"en": "Ramipril", "uk": "Раміприл", "es": "Ramipril"}, ("ramipril", "раміприл")),
    ({"en": "Losartan", "uk": "Лозартан", "es": "Losartán"}, ("losartan", "losartán", "лозартан")),
    ({"en": "Bisoprolol", "uk": "Бісопролол", "es": "Bisoprolol"}, ("bisoprolol", "бісопролол")),
    ({"en": "Amoxicillin", "uk": "Амоксицилін", "es": "Amoxicilina"},
     ("amoxicillin", "amoxicilina", "амоксицилін")),
    ({"en": "Colecalciferol (vitamin D3)", "uk": "Холекальциферол (вітамін D3)",
      "es": "Colecalciferol (vitamina D3)"},
     ("vitamin d3", "colecalciferol", "cholecalciferol", "vitamina d3", "вітамін d3", "холекальциферол")),
    ({"en": "Ferrous sulfate", "uk": "Заліза сульфат", "es": "Sulfato ferroso"},
     ("ferrous sulfate", "ferrous sulphate", "sulfato ferroso", "заліза сульфат", "сульфат заліза")),
    ({"en": "Folic acid", "uk": "Фолієва кислота", "es": "Ácido fólico"},
     ("folic acid", "ácido fólico", "фолієва кислота")),
]

ALLERGENS: list[tuple[dict[str, str], tuple[str, ...]]] = [
    ({"en": "Penicillin", "uk": "Пеніцилін", "es": "Penicilina"},
     ("penicillin", "penicillins", "penicilina", "penicilinas", "пеніцилін", "пеніциліни")),
    ({"en": "Amoxicillin", "uk": "Амоксицилін", "es": "Amoxicilina"},
     ("amoxicillin", "amoxicilina", "амоксицилін")),
    ({"en": "Cephalosporins", "uk": "Цефалоспорини", "es": "Cefalosporinas"},
     ("cephalosporins", "cefalosporinas", "цефалоспорини")),
    ({"en": "Sulfonamides", "uk": "Сульфаніламіди", "es": "Sulfamidas"},
     ("sulfonamides", "sulfa drugs", "sulfamidas", "сульфаніламіди")),
    ({"en": "Acetylsalicylic acid", "uk": "Ацетилсаліцилова кислота", "es": "Ácido acetilsalicílico"},
     ("aspirin", "acetylsalicylic acid", "ácido acetilsalicílico", "аспірин", "ацетилсаліцилова кислота")),
    ({"en": "Ibuprofen", "uk": "Ібупрофен", "es": "Ibuprofeno"}, ("ibuprofen", "ibuprofeno", "ібупрофен")),
    ({"en": "NSAIDs", "uk": "НПЗП", "es": "AINE"}, ("nsaids", "nsaid", "aine", "aines", "нпзп")),
    ({"en": "Codeine", "uk": "Кодеїн", "es": "Codeína"}, ("codeine", "codeína", "кодеїн")),
    ({"en": "Iodinated contrast", "uk": "Йодовмісні контрастні речовини", "es": "Contraste yodado"},
     ("iodinated contrast", "iodine contrast", "contraste yodado", "йодовмісний контраст")),
    ({"en": "Latex", "uk": "Латекс", "es": "Látex"}, ("latex", "látex", "латекс")),
    ({"en": "Peanut", "uk": "Арахіс", "es": "Cacahuete"}, ("peanut", "peanuts", "cacahuete", "арахіс")),
    ({"en": "Egg", "uk": "Яйця", "es": "Huevo"}, ("egg", "eggs", "huevo", "яйця", "яйце")),
    ({"en": "Cow's milk", "uk": "Коров'яче молоко", "es": "Leche de vaca"},
     ("milk", "cow's milk", "leche", "leche de vaca", "молоко", "коров'яче молоко")),
    ({"en": "Pollen", "uk": "Пилок рослин", "es": "Polen"}, ("pollen", "polen", "пилок", "пилок рослин")),
    ({"en": "House dust mites", "uk": "Кліщі домашнього пилу", "es": "Ácaros del polvo"},
     ("dust mites", "house dust mites", "house dust mite", "ácaros del polvo", "кліщі домашнього пилу")),
    ({"en": "Bee venom", "uk": "Отрута бджіл", "es": "Veneno de abeja"},
     ("bee venom", "bee sting", "veneno de abeja", "отрута бджіл", "укус бджоли")),
    ({"en": "Wasp venom", "uk": "Отрута ос", "es": "Veneno de avispa"},
     ("wasp venom", "wasp sting", "veneno de avispa", "отрута ос", "укус оси")),
]

REACTIONS: list[tuple[dict[str, str], tuple[str, ...]]] = [
    ({"en": "rash", "uk": "висип", "es": "exantema"}, ("rash", "skin rash", "exantema", "erupción", "висип")),
    ({"en": "hives", "uk": "кропив'янка", "es": "urticaria"},
     ("hives", "urticaria", "кропив'янка", "кропивниця")),
    ({"en": "anaphylaxis", "uk": "анафілаксія", "es": "anafilaxia"},
     ("anaphylaxis", "anaphylactic shock", "anafilaxia", "анафілаксія", "анафілактичний шок")),
    ({"en": "angioedema", "uk": "ангіонабряк", "es": "angioedema"},
     ("angioedema", "quincke's oedema", "quincke's edema", "angioedema", "ангіонабряк", "набряк квінке")),
    ({"en": "itching", "uk": "свербіж", "es": "prurito"}, ("itching", "itch", "pruritus", "prurito", "свербіж")),
    ({"en": "shortness of breath", "uk": "задишка", "es": "disnea"},
     ("shortness of breath", "dyspnoea", "dyspnea", "disnea", "задишка")),
    ({"en": "wheezing", "uk": "свистяче дихання", "es": "sibilancias"},
     ("wheezing", "sibilancias", "свистяче дихання")),
    ({"en": "nausea", "uk": "нудота", "es": "náuseas"}, ("nausea", "náuseas", "нудота")),
    ({"en": "vomiting", "uk": "блювання", "es": "vómitos"}, ("vomiting", "vómitos", "блювання")),
    ({"en": "diarrhoea", "uk": "діарея", "es": "diarrea"}, ("diarrhoea", "diarrhea", "diarrea", "діарея")),
]


def key(text: str | None) -> str:
    """How two spellings of one entry are matched: case, spacing and ’ do not count."""
    return re.sub(r"\s+", " ", (text or "").replace("’", "'")).strip().casefold()


def _index(entries) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for names, spellings in entries:
        for spelling in spellings:
            out[key(spelling)] = names
    return out


_MEDICATIONS = _index(MEDICATIONS)
# every name a code's diagnosis may be entered under: its titles, and those common names
_DIAGNOSIS_NAMES = {code: {key(t) for t in titles.values()} | {key(n) for n in DIAGNOSIS_NAMES.get(code, ())}
                    for code, titles in DIAGNOSES.items()}
_ALLERGENS = _index(ALLERGENS)
_REACTIONS = _index(REACTIONS)


def as_entered(text: str | None) -> dict | None:
    return None if not text else {"text": text, "translated": False}


def _lookup(index: dict, text: str | None, lang: str) -> dict | None:
    if not text:
        return None
    names = index.get(key(text))
    return {"text": names[lang], "translated": True} if names else as_entered(text)


def medication(name: str | None, lang: str) -> dict | None:
    return _lookup(_MEDICATIONS, name, lang)


def allergen(name: str | None, lang: str) -> dict | None:
    return _lookup(_ALLERGENS, name, lang)


def reaction(text: str | None, lang: str) -> dict | None:
    return _lookup(_REACTIONS, text, lang)


def diagnosis(name: str | None, icd10: str | None, lang: str) -> dict | None:
    """By the ICD-10 code, but only when the name entered says the same thing (one of the code's
    titles or common names): a mistyped code never puts another diagnosis in place of the user's
    words. Otherwise the name as entered; the code is printed beside it either way."""
    code = (icd10 or "").strip().upper()
    titles = DIAGNOSES.get(code)
    if titles and (not name or key(name) in _DIAGNOSIS_NAMES[code]):
        return {"text": titles[lang], "translated": True}
    return as_entered(name)
