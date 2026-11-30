"""Проверить чтение таблиц после сохранения в Windows-1251 и Unicode."""
import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(path) for path in (HERE.parent / "iri_packages").glob("*.whl")]
from update_ltm import fingerprint, migrate, read_graph, rows


def verify(early):
    with TemporaryDirectory(prefix="ltm encoding ") as temp:
        folder = Path(temp)
        for encoding in ("utf-8", "utf-8-sig", "cp1251", "utf-16"):
            data_dir = folder / encoding
            data_dir.mkdir()
            for name in ("iri", "names", "deleted", "structure_patches", "versions"):
                source = HERE / f"{name}.txt"
                text = source.read_text(encoding="utf-8-sig")
                # Python-литералы сохраняют редкие символы через escape-последовательности.
                raw = text.encode(encoding, errors="backslashreplace")
                (data_dir / source.name).write_bytes(raw)
                assert rows(data_dir / f"{name}.tsv") == rows(HERE / f"{name}.tsv")
            print(f"PASS: все пять таблиц в {encoding}", flush=True)
        # Воспроизвести именно сообщённый байт 0xCF в начале файла с комментарием.
        ansi = folder / "cp1251"
        assert (ansi / "iri.txt").read_bytes()[2] == 0xCF
        sample = folder / "sample.tsv"
        sample.write_bytes("iri\tname\nexample\tНаименование\n".encode("cp1251"))
        assert rows(sample) == [{"iri": "example", "name": "Наименование"}]
        source = early
        target = HERE.parent / "2026-11-26-ltm-mpsa-catalog/set-1/LTM.owl"
        output = folder / "LTM_updated.owl"
        migrate(source, output, ansi)
        assert fingerprint(read_graph(output)) == fingerprint(read_graph(target))
        print("PASS: миграция со всеми таблицами в Windows-1251 даёт актуальную ЛТМ.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path)
    verify(parser.parse_args().early)
