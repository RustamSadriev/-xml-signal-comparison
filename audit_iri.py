"""Сверить происхождение old_iri и конечные адреса по истории самостоятельной ЛТМ."""
import argparse
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent
sys.path[:0] = [str(path) for path in (RESULTS / "iri_packages").glob("*.whl")]
from rdflib import OWL, RDF, URIRef
from update_ltm import read_graph, rename, rows


def declarations(graph):
    return {str(subject): kind for kind in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty)
            for subject in graph.subjects(RDF.type, kind) if isinstance(subject, URIRef)}


def audit(early, later):
    records = rows(HERE / "iri.tsv")
    mapping = {row["old_iri"]: row["new_iri"] for row in records}
    assert len(mapping) == len(records) == 1913
    assert all(old != new for old, new in mapping.items())
    assert not mapping.keys() & set(mapping.values())
    graphs = [read_graph(path) for path in (
        early, later,
        RESULTS / "2026-11-26-ltm-iri-step1/Signals_iri_step1.owl",
        RESULTS / "2026-11-26-ltm-iri-step2/Signals_iri_step2.owl",
        RESULTS / "2026-11-26-ltm-iri-final/Signals_final.owl",
        RESULTS / "2026-11-26-ltm-comments/Signals_comments.owl",
        RESULTS / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl")]
    # Четыре адреса относятся к этапу после 21 замены и до следующих 67.
    journal = RESULTS / "2026-11-26-ltm-mpsa-catalog/ltm_iri_renames.tsv"
    with journal.open(encoding="utf-8-sig", newline="") as stream:
        prefix = "http://company.classification/ltm#"
        intermediate_mapping = {prefix + row["old_ltm_local"]: prefix + row["new_ltm_local"]
                                for row in csv.DictReader(stream, delimiter="\t")}
    reconstructed = rename(graphs[-2], intermediate_mapping)
    observed = {str(term) for graph in graphs for triple in graph for term in triple
                if isinstance(term, URIRef)}
    intermediate = set(mapping) - observed
    observed.update(str(term) for triple in reconstructed for term in triple if isinstance(term, URIRef))
    assert set(mapping) <= observed
    current = declarations(graphs[-1])
    old = declarations(graphs[0])
    deleted = {row["iri"] for row in rows(HERE / "deleted.tsv")}
    retained = {iri: mapping.get(iri, iri) for iri in old if iri not in deleted}
    assert len(retained) == len(set(retained.values())) == 920
    assert set(retained.values()) == set(current)
    assert all(old[iri] == current[target] for iri, target in retained.items())
    assert len(set(old) & deleted) == 9
    assert not set(current) & mapping.keys()
    all_current_terms = {str(term) for triple in graphs[-1] for term in triple if isinstance(term, URIRef)}
    absent_targets = set(mapping.values()) - all_current_terms
    assert absent_targets <= deleted
    styled = sorted(iri for iri in old if iri.split("#")[-1].startswith(("class_", "attr_", "link_", "attribute_")))
    report = [
        "Проверка опубликованной таблицы iri.txt — 30 ноября 2026 года", "",
        "old_iri содержит адреса нескольких исторических версий самостоятельной ЛТМ.",
        "В таблице 1913 уникальных исходных адресов. Каждый ведёт сразу к конечному адресу.",
        "Повторяющихся old_iri, тождественных замен, цепочек и циклов нет.",
        "Конечных актуальных IRI сущностей в столбце old_iri нет.",
        "Все 1913 исходных адресов подтверждены сохранёнными моделями и промежуточным этапом.",
        f"Адресов из реконструированного этапа после 21 замены: {len(intermediate)}.", "",
        "Самая ранняя Signals содержит 929 сущностей.",
        "Девять удалённых сущностей присутствуют в журнале удалений.",
        "Все 920 сохранённых сущностей сопоставлены с актуальными IRI один к одному.",
        "Типы классов, объектных свойств и свойств данных при сопоставлении совпадают.",
        f"Сущностей с фрагментами class_/attr_/link_/attribute_ уже в ранней Signals: {len(styled)}.",
        "Их исходные адреса:", *styled, "",
        "Два отсутствующих в актуальной модели конечных адреса относятся к удалениям:",
        *sorted(absent_targets), "",
        "Эти строки поддерживают историю переименования. Удаления применяются следующим шагом.",
        "PASS — происхождение адресов, конечные IRI, полнота ранней Signals и типы сущностей.",
    ]
    path = HERE / "iri_audit.txt"
    path.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report[:17]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path)
    parser.add_argument("later", type=Path)
    args = parser.parse_args()
    audit(args.early, args.later)
