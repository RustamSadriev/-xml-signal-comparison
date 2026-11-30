"""Проверить миграцию всех сохранённых самостоятельных версий ЛТМ."""
import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent
sys.path[:0] = [str(path) for path in (RESULTS / "iri_packages").glob("*.whl")]
from rdflib import RDF, RDFS, OWL, URIRef
from update_ltm import fingerprint, migrate, read_graph


def verify(early, later):
    expected = read_graph(RESULTS / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl")
    sources = [early, later,
               RESULTS / "2026-11-26-ltm-iri-step1/Signals_iri_step1.owl",
               RESULTS / "2026-11-26-ltm-iri-step2/Signals_iri_step2.owl",
               RESULTS / "2026-11-26-ltm-iri-final/Signals_final.owl",
               RESULTS / "2026-11-26-ltm-comments/Signals_comments.owl",
               RESULTS / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl"]
    expected_digest = fingerprint(expected)
    with TemporaryDirectory(prefix="ltm update проверка ") as temp:
        folder = Path(temp)
        for index, source in enumerate(sources):
            before = source.read_bytes()
            output = folder / f"ЛТМ результат {index}.owl"
            migrate(source, output, HERE)
            actual = read_graph(output)
            assert fingerprint(actual) == expected_digest
            assert sum(isinstance(node, URIRef) for node in actual.subjects(RDF.type, OWL.Class)) == 815
            assert len(list(actual.subjects(RDF.type, OWL.ObjectProperty))) == 64
            assert len(list(actual.subjects(RDF.type, OWL.DatatypeProperty))) == 41
            assert len(list(actual.triples((None, RDFS.label, None)))) == 926
            assert not list(actual.triples((None, RDFS.comment, None)))
            assert source.read_bytes() == before
            try:
                migrate(source, output, HERE)
            except ValueError:
                pass
            else:
                raise AssertionError("Перезаписан существующий результат")
        again = folder / "Повторное обновление.owl"
        migrate(output, again, HERE)
        assert fingerprint(read_graph(again)) == expected_digest
        # Новая рабочая сущность должна потребовать сверки, а не исчезнуть из результата.
        modified = read_graph(later)
        modified.add((URIRef("http://company.classification/ltm#work_custom"), RDF.type, OWL.Class))
        unknown = folder / "Изменённая рабочая модель.owl"
        modified.serialize(unknown, format="xml")
        rejected = folder / "Не должен появиться.owl"
        try:
            migrate(unknown, rejected, HERE)
        except ValueError as error:
            assert "Структура отличается" in str(error)
        else:
            raise AssertionError("Неизвестные изменения проигнорированы")
        assert not rejected.exists()
    print("PASS: 7 версий, повторный запуск, русские пути, защита исходника и неизвестных изменений.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path)
    parser.add_argument("later", type=Path)
    args = parser.parse_args()
    verify(args.early, args.later)
