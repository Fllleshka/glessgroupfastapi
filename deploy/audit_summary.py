"""Итог pip-audit для пайплайна (job audit в deploy.yml).

Читает JSON-отчёт pip-audit, печатает найденные уязвимости аннотациями ::warning:: (видны на странице запуска)
и пишет в GITHUB_OUTPUT: vulns — сколько уязвимостей (или «error», если отчёт не прочитан),
packages — уязвимые пакеты через запятую. Всегда завершается с кодом 0: уязвимости деплой не останавливают,
о них сообщает строка «🛡 Уязвимости» в уведомлении.
"""
import json
import os
import sys
from pathlib import Path


# Отчёт pip-audit → [(пакет, версия, [id уязвимостей])], только пакеты с уязвимостями.
# pip-audit бывает повторяет одну уязвимость у пакета дважды — id без повторов, в порядке отчёта
def vulnerable(report: dict) -> list[tuple[str, str, list[str]]]:
    found = []
    for dependency in report.get("dependencies", []):
        ids = list(dict.fromkeys(vuln.get("id", "?") for vuln in dependency.get("vulns") or []))
        if ids:
            found.append((dependency.get("name", "?"), dependency.get("version", "?"), ids))
    return found


def outputs(found: list[tuple[str, str, list[str]]]) -> dict[str, str]:
    return {"vulns": str(sum(len(ids) for _, _, ids in found)),
            "packages": ", ".join(name for name, _, _ in found)}


def write_outputs(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as file:
        for key, value in values.items():
            file.write(f"{key}={value}\n")


def main(path: Path) -> int:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"Отчёт pip-audit не прочитан: {type(e).__name__}")
        write_outputs({"vulns": "error", "packages": ""})
        return 0
    found = vulnerable(report)
    for name, version, ids in found:
        print(f"::warning::{name} {version}: {', '.join(ids)}")
    if not found:
        print("Уязвимостей не найдено")
    write_outputs(outputs(found))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "audit.json")))
