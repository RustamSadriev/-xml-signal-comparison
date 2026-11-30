"""Проверить замены на рабочих копиях с дополнительными данными."""
import argparse
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(path) for path in (HERE.parent / "iri_packages").glob("*.whl")]
from rdflib import BNode, Graph, Literal, Namespace, OWL, RDF, RDFS, URIRef
from update_ltm import fingerprint, migrate, read_graph, rename, rows


def verify(early):
    target = read_graph(HERE.parent / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl")
    mapping = {row["old_iri"]: row["new_iri"] for row in rows(HERE / "iri.tsv")}
    swrl = Namespace("http://www.w3.org/2003/11/swrl#")
    with TemporaryDirectory(prefix="ltm гибкое обновление ") as temp:
        folder = Path(temp)
        # Дополнительные классы, метаданные и новые связи не блокируют историю ранней версии.
        source = read_graph(early)
        custom = URIRef("http://company.classification/signals#work_custom")
        extra = Graph()
        extra.add((custom, RDF.type, OWL.Class))
        extra.add((custom, RDFS.subClassOf, URIRef("http://company.classification/signals#building")))
        extra.add((custom, RDFS.comment, Literal("Рабочий класс", lang="ru")))
        extra.add((URIRef("http://company.classification/signals"), URIRef("urn:local:note"), Literal("Сохранено на работе")))
        for triple in extra:
            source.add(triple)
        input_path = folder / "Signals.owl"
        source.serialize(input_path, format="xml")
        output = folder / "ltm_fresh.owl"
        migrate(input_path, output, HERE)
        expected_extra = rename(extra, mapping)
        for s, p, o in list(expected_extra):
            if p == RDFS.comment:
                expected_extra.remove((s, p, o))
                expected_extra.add((s, RDFS.label, o))
        assert fingerprint(read_graph(output)) == fingerprint(target + expected_extra)
        repeated = folder / "ltm_again.owl"
        migrate(output, repeated, HERE)
        assert fingerprint(read_graph(repeated)) == fingerprint(read_graph(output))

        # Три основные таблицы достаточны для прямого обновления частичной модели.
        data_dir = folder / "Три таблицы"
        data_dir.mkdir()
        for name in ("iri", "names", "deleted"):
            shutil.copyfile(HERE / f"{name}.txt", data_dir / f"{name}.txt")
        tiny = Graph()
        building = URIRef("http://company.classification/signals#building")
        final_building = URIRef(mapping[str(building)])
        tiny.add((building, RDF.type, OWL.Class))
        tiny.add((building, RDFS.comment, Literal("Здание")))
        tiny.add((custom, RDF.type, OWL.Class))
        tiny.add((custom, RDFS.subClassOf, building))
        tiny.add((custom, RDFS.comment, Literal("Рабочий класс", lang="ru")))
        removed = URIRef("http://company.classification/signals#UPS")
        tiny.add((removed, RDF.type, OWL.Class))
        # Удаление ограничения вместе со списком и внешней ссылкой на аксиому.
        expression, restriction, members = BNode(), BNode(), BNode()
        tiny.add((custom, OWL.equivalentClass, expression))
        tiny.add((expression, OWL.intersectionOf, members))
        tiny.add((members, RDF.first, restriction))
        tiny.add((members, RDF.rest, RDF.nil))
        tiny.add((restriction, RDF.type, OWL.Restriction))
        tiny.add((restriction, OWL.onProperty, URIRef("urn:local:property")))
        tiny.add((restriction, OWL.someValuesFrom, removed))
        # Именованное правило с удаляемым классом удаляется целиком.
        bad_rule, head, body = URIRef("urn:local:bad_rule"), BNode(), BNode()
        tiny.add((bad_rule, RDF.type, swrl.Imp))
        tiny.add((bad_rule, swrl.head, head))
        tiny.add((bad_rule, swrl.body, body))
        tiny.add((head, RDF.type, swrl.ClassAtom))
        tiny.add((head, swrl.classPredicate, removed))
        tiny.add((body, RDF.type, swrl.ClassAtom))
        tiny.add((body, swrl.classPredicate, custom))
        # Независимое правило со ссылкой на переименуемый класс сохраняется.
        good_rule, atom = URIRef("urn:local:good_rule"), BNode()
        tiny.add((good_rule, RDF.type, swrl.Imp))
        tiny.add((good_rule, swrl.body, atom))
        tiny.add((atom, RDF.type, swrl.ClassAtom))
        tiny.add((atom, swrl.classPredicate, building))
        tiny.serialize(input_path, format="xml")
        partial = folder / "partial_updated.owl"
        migrate(input_path, partial, data_dir)
        actual = read_graph(partial)
        assert removed not in {term for triple in actual for term in triple}
        assert not list(actual.triples((bad_rule, None, None)))
        assert not list(actual.triples((custom, OWL.equivalentClass, None)))
        assert (good_rule, RDF.type, swrl.Imp) in actual
        assert list(actual.triples((None, swrl.classPredicate, final_building)))
        assert (custom, RDFS.subClassOf, final_building) in actual
        assert (custom, RDFS.label, Literal("Рабочий класс", lang="ru")) in actual
        assert (final_building, RDFS.label, Literal("Объект: Здание [ЛТМ]", lang="ru")) in actual
        assert len(set(actual.subjects(RDF.type, OWL.Class))) == 2
        assert not list(actual.triples((None, RDFS.comment, None)))
    print("PASS: дополнительный класс и метаданные, частичная модель, три таблицы, удаления списков и правил, повторный запуск.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path, help="Ранняя исходная Signals_renamed.owl")
    verify(parser.parse_args().early)
