"""Проверить исходную Signals со старыми фрагментами и пространствами имён."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
WHEELS = [str(path) for path in (HERE.parent / "iri_packages").glob("*.whl")]
sys.path[:0] = WHEELS
from rdflib import Literal, URIRef, RDFS
from update_ltm import fingerprint, normalize_legacy_namespaces, read_graph, rename


def verify(early):
    source = read_graph(early)
    source_digest = fingerprint(source)
    terms = {term for triple in source for term in triple if isinstance(term, URIRef)}
    terms.update(term.datatype for triple in source for term in triple
                 if isinstance(term, Literal) and term.datatype)
    for domain in ("company.classification", "transneft.classification"):
        for scheme in ("http", "https"):
            mapping = {}
            for term in terms:
                parts = urlsplit(str(term))
                if parts.netloc == "company.classification" and parts.path in {"/signals", "/ltm", "/asutp"}:
                    mapping[str(term)] = urlunsplit((scheme, domain, parts.path, "", parts.fragment))
            legacy = rename(source, mapping)
            normalized, changes = normalize_legacy_namespaces(legacy)
            assert fingerprint(normalized) == source_digest
            print(f"PASS: пространство {scheme}://{domain}, нормализовано {changes} IRI", flush=True)

    with TemporaryDirectory(prefix="old Signals CLI ") as temp:
        folder = Path(temp)
        shutil.copyfile(HERE / "update_ltm.py", folder / "update_ltm.py")
        for name in ("iri", "names", "deleted", "structure_patches", "versions"):
            shutil.copyfile(HERE / f"{name}.txt", folder / f"{name}.txt")
        # Последняя проверенная legacy-копия имеет https://transneft... и старые фрагменты.
        legacy.serialize(folder / "Signals.owl", format="xml")
        env = os.environ | {"PYTHONPATH": os.pathsep.join(WHEELS)}
        result = subprocess.run([sys.executable, "update_ltm.py", "Signals.owl", "ltm_fresh.owl"],
                                cwd=folder, env=env, text=True, capture_output=True)
        print(result.stdout, flush=True)
        assert result.returncode == 0, result.stderr
        actual = read_graph(folder / "ltm_fresh.owl")
        target = read_graph(HERE.parent / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl")
        assert fingerprint(actual) == fingerprint(target)
        prefix = "http://company.classification/ltm#"
        assert (URIRef(prefix + "class_object_building"), RDFS.label,
                Literal("Объект: Здание [ЛТМ]", lang="ru")) in actual
        assert (URIRef(prefix + "class_signal_on-comand"), RDFS.label,
                Literal("Сигнал: Включить [ЛТМ]", lang="ru")) in actual
        assert (URIRef(prefix + "class_signal_start"), RDFS.label,
                Literal("Сигнал: Запустить [ЛТМ]", lang="ru")) in actual
    print("PASS: исходная Signals обновлена через CLI, две команды сохранены разными классами.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path, help="Самая ранняя Signals_renamed.owl")
    verify(parser.parse_args().early)
