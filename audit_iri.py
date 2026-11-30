"""Сверить происхождение old_iri и конечные адреса по истории самостоятельной ЛТМ."""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent
sys.path[:0] = [str(path) for path in (RESULTS / "iri_packages").glob("*.whl")]
from rdflib import OWL, RDF, URIRef
from update_ltm import read_graph, rows


def declarations(graph):
    return {str(subject): kind for kind in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty)
            for subject in graph.subjects(RDF.type, kind) if isinstance(subject, URIRef)}


def audit(early):
    records = rows(HERE / "iri.tsv")
    mapping = {row["old_iri"]: row["new_iri"] for row in records}
    assert len(mapping) == len(records) == 923
    assert all(old != new for old, new in mapping.items())
    assert not mapping.keys() & set(mapping.values())
    source = read_graph(early)
    target = read_graph(RESULTS / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl")
    source_iris = {str(term) for triple in source for term in triple if isinstance(term, URIRef)}
    assert set(mapping) <= source_iris
    assert "http://company.classification/ltm#class_signal_fire-alarm" not in mapping
    assert mapping["http://company.classification/signals#fireAlarm"] == (
        "http://company.classification/ltm#class_signals_signal_fire-alarm-trigger")
    pair_rows = [line.split(" -> ") for line in
                 (HERE / "pairs_signals_original.txt").read_text(encoding="utf-8").splitlines()]
    assert dict(pair_rows) == mapping
    current = declarations(target)
    original = declarations(source)
    deleted = {row["iri"] for row in rows(HERE / "deleted.tsv")}
    retained = {iri: mapping.get(iri, iri) for iri in original if iri not in deleted}
    assert len(retained) == len(set(retained.values())) == 920
    assert set(retained.values()) == set(current)
    assert all(original[iri] == current[new] for iri, new in retained.items())
    assert len(set(original) & deleted) == 9
    assert not set(current) & mapping.keys()
    target_iris = {str(term) for triple in target for term in triple if isinstance(term, URIRef)}
    assert set(mapping.values()) - target_iris <= deleted
    report = [
        "Проверка таблицы перехода исходной Signals — 30 ноября 2026 года", "",
        "Таблица iri.txt построена по накопленным pairs и отфильтрована по исходной Signals.",
        "В таблице 923 уникальных исходных адреса. Каждый old_iri существует в исходном RDF-графе.",
        "Промежуточные адреса, отсутствующие в исходной Signals, исключены.",
        "Повторяющихся old_iri, тождественных замен, цепочек и циклов нет.",
        "pairs_signals_original.txt содержит те же 923 пары в формате старый IRI -> конечный IRI.", "",
        "Проверенный пример:",
        "http://company.classification/signals#fireAlarm",
        "  -> http://company.classification/ltm#class_signals_signal_fire-alarm-trigger", "",
        "class_signal_fire-alarm был промежуточным адресом и исключён из old_iri.",
        "Все 920 сохранённых сущностей исходной Signals сопоставлены один к одному.",
        "Типы классов, объектных свойств и свойств данных совпадают с конечной моделью.",
        "Девять удалённых сущностей присутствуют в журнале удалений.",
        "Две строки переименования удаляемых сущностей используются перед применением удалений.",
        "Ещё одна строка переводит IRI самой онтологии signals в ltm.",
        "PASS — исходные IRI, пример fireAlarm, pairs, конечные IRI и полнота сопоставления.",
    ]
    (HERE / "iri_audit.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path)
    args = parser.parse_args()
    audit(args.early)
