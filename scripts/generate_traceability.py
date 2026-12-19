"""Automatic generator for docs/TRACEABILITY.md from @pytest.mark.req(...) markers.

Usage:
    python3 scripts/generate_traceability.py          # regenerate docs/TRACEABILITY.md
    python3 scripts/generate_traceability.py --check  # verify docs/TRACEABILITY.md is up to date
"""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = REPO_ROOT / "tests"
TRACEABILITY_PATH = REPO_ROOT / "docs" / "TRACEABILITY.md"


@dataclass(frozen=True)
class RequirementEntry:
    req_id: str
    summary: str
    architecture: str
    backlog_tasks: str
    target_tests: str
    release: str = "MVP"


REQUIREMENT_CATALOG: tuple[RequirementEntry, ...] = (
    RequirementEntry("FR-001", "Профиль, стратификация, RMR, ИМТ", "`M1`, `M11`", "`T-02.1`, `T-04.2`, `T-07.4`, `T-08.4`", "Unit + `SC-01`, `SC-20`"),
    RequirementEntry("FR-002", "Учёт тренировок, $W_{\\text{eff}}$, $>4$ MAD", "`M2`, `M10`, `ADR-004`", "`T-02.3`, `T-03.1`, `T-08.3`", "Unit + `SC-09`, `SC-11`, `SC-24`"),
    RequirementEntry("FR-003", "Два режима питания (`basic`/`full`)", "`M4`, `M11`", "`T-02.1`, `T-04.4`", "Unit + `SC-02`, `SC-12`"),
    RequirementEntry("FR-004", "Чек-ины (1–5 / 0–10), кардио, контекст", "`M6`, `M10`", "`T-02.1`, `T-04.3`, `T-08.4`", "Unit + `SC-13`, `SC-22`, `SC-23`"),
    RequirementEntry("FR-005", "Сетка без интерполяции, эпохи", "`M11`, `ADR-004`, `ADR-006`", "`T-02.1`, `T-03.3`, `T-07.2`", "Integration + `SC-06`, `SC-14`"),
    RequirementEntry("FR-006", "Импорт носимых устройств `[v1.5+]`", "`M9`, `ADR-006`", "`T-09.1`, `T-09.2`", "Contract + `SC-18`, `SC-19`", "v1.5+"),
    RequirementEntry("FR-007", "Двухуровневое силовое состояние", "`M2`, `M7`", "`T-02.2`, `T-03.2`, `T-04.1`", "Unit + `SC-11`, `SC-14`"),
    RequirementEntry("FR-008", "Генератор стартового плана (`D1`)", "`M3`", "`T-04.2`, `T-05.2`", "Unit + `SC-01`"),
    RequirementEntry("FR-009", "Тактическая авторегуляция весов (`D3`)", "`M3`, `M8`", "`T-05.2`", "Parametrized + `AC-005`"),
    RequirementEntry("FR-010", "Титрация объёма (`D4`) и циклы (`D7`)", "`M3`, `M8`", "`T-04.2`, `T-05.2`", "Unit + `SC-25`"),
    RequirementEntry("FR-011", "Плато (`D5`) и реактивный deload (`D6`)", "`M7`, `M8`", "`T-03.4`, `T-05.3`", "Unit + `AC-004`"),
    RequirementEntry("FR-012", "Тейпер и силовой пресет `[v1.5+]`", "`M3`, `M8`", "`T-09.4`", "Unit", "v1.5+"),
    RequirementEntry("FR-013", "Многомерный мониторинг R4 (MAA)", "`M6`", "`T-03.3`, `T-04.3`, `T-08.6`", "Unit + `SC-17`–`SC-19`"),
    RequirementEntry("FR-014", "Калман `[MVP]` / Hall-EKF `[v1.5+]` и `D8`", "`M5`, `M8`", "`T-03.5`, `T-04.4`, `T-05.4`, `T-09.3`", "Monte Carlo (`AC-001`), Backtest (`AC-003`)"),
    RequirementEntry("FR-015", "Барьер безопасности, REDs, режимы (`D9`)", "`M8`, `ADR-005`", "`T-05.1`, `T-08.4`", "Hypothesis + `AC-002`, `SC-20`–`SC-22`"),
    RequirementEntry("FR-016", "`BDLM-AR` + FDR и микроэксперименты `[v2]`", "`M7`, `M8`", "`T-10.1`, `T-10.2`", "Simulation (`AC-008`)", "v2"),
    RequirementEntry("FR-017", "Уверенность, 3-частные объяснения, аудит", "`M8`, `M11`, `ADR-005`", "`T-05.5`, `T-07.3`, `T-07.5`, `T-08.5`", "Unit + `causal_lint` + `AC-007`"),
    RequirementEntry("BR-001", "Безусловный приоритет безопасности", "`M8`, `ADR-005`", "`T-05.1`", "Hypothesis + `AC-002`"),
    RequirementEntry("BR-002", "Запрет невалидных метрик и композитов", "`M6`, `M9`, `M11`", "`T-02.2`, `T-04.3`, `T-07.1`, `T-09.1`", "Schema + Unit"),
    RequirementEntry("BR-003", "Без интерполяции, $>4$ MAD, эпохи", "`M2`, `M11`, `ADR-004`, `ADR-006`", "`T-03.1`, `T-07.2`, `T-09.1`", "Integration + `SC-06`, `SC-09`, `SC-14`"),
    RequirementEntry("BR-004", "Границы валидности $\\widehat{\\text{e1RM}}$", "`M7`", "`T-03.2`", "Unit + Hypothesis + `SC-11`"),
    RequirementEntry("BR-005", "Лимиты объёма и компоновки", "`M2`, `M3`", "`T-02.3`, `T-04.1`, `T-04.2`", "Unit + `SC-25`"),
    RequirementEntry("BR-006", "Блок прогрессии при дефиците/боли", "`M8`", "`T-05.1`, `T-05.2`", "Unit + `SC-22`"),
    RequirementEntry("BR-007", "Deload без полной отмены тренировок", "`M3`, `M8`", "`T-04.2`, `T-05.3`", "Unit"),
    RequirementEntry("BR-008", "Полы питания и флаг недоучёта", "`M4`, `M8`", "`T-04.4`, `T-05.4`", "Hypothesis + `SC-15`"),
    RequirementEntry("BR-009", "Фазовые ворота персонализации (0–3)", "`M8`", "`T-05.2`–`T-05.4`, `T-10.1`", "Unit + `SC-03`"),
    RequirementEntry("BR-010", "Гибридная автономность и `causal_lint`", "`M8`, `M10`, `ADR-005`", "`T-05.5`, `T-07.1`, `T-08.5`", "Unit + DB `CHECK`"),
    RequirementEntry("NFR-001", "Детерминизм расчётов", "`M8`, `M11`, `ADR-004`", "`T-07.3`", "Unit + Replay"),
    RequirementEntry("NFR-002", "Аудируемость и трассировка требований", "`M11`, CI", "`T-01.2`, `T-07.3`", "Tooling + Audit"),
    RequirementEntry("NFR-004", "Устойчивость к пропускам и MAD=0", "`M5`, `M7`", "`T-03.3`, `T-03.5`", "Hypothesis + `SC-06`"),
    RequirementEntry("NFR-005", "Изоляция доменного ядра от БД и UI", "`ADR-001`", "`T-01.1`", "Architecture AST test"),
    RequirementEntry("ADR-001", "Модульный монолит с изоляцией `domain/`", "`M1`–`M11`", "`T-01.1`", "Architecture AST test"),
    RequirementEntry("ADR-002", "PostgreSQL-only стек без Redis/Celery", "`M11`, Docker", "`T-01.1`, `T-07.1`, `T-07.6`", "Architecture + Integration"),
    RequirementEntry("ADR-003", "Версионируемый `AlgorithmVersion` без хардкода", "`M5`, `M7`, `M8`", "`T-01.1`, `T-02.4`", "Unit"),
)


def _extract_req_ids_from_decorators(decorators: list[ast.expr]) -> list[str]:
    """Extract string requirement IDs from @pytest.mark.req(...) decorators."""
    req_ids: list[str] = []
    for dec in decorators:
        if not isinstance(dec, ast.Call):
            continue
        func = dec.func
        is_req_marker = False
        if isinstance(func, ast.Attribute) and func.attr == "req":
            is_req_marker = True
        elif isinstance(func, ast.Name) and func.id == "req":
            is_req_marker = True
        if not is_req_marker:
            continue
        for arg in dec.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                req_ids.append(arg.value)
    return req_ids


def collect_req_tests_from_source(source: str, rel_path: str) -> dict[str, list[str]]:
    """Parse a Python test file and return mapping req_id -> list of test node paths."""
    tree = ast.parse(source, filename=rel_path)
    mapping: dict[str, list[str]] = {}

    def _record(ids: list[str], node_id: str) -> None:
        for req_id in ids:
            mapping.setdefault(req_id, []).append(node_id)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            ids = _extract_req_ids_from_decorators(node.decorator_list)
            if ids:
                _record(ids, f"{rel_path}::{node.name}")
        elif isinstance(node, ast.ClassDef):
            class_ids = _extract_req_ids_from_decorators(node.decorator_list)
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                    method_ids = _extract_req_ids_from_decorators(item.decorator_list)
                    combined = list(dict.fromkeys(class_ids + method_ids))
                    if combined:
                        _record(combined, f"{rel_path}::{node.name}::{item.name}")
    return mapping


def scan_tests_directory(tests_dir: Path, repo_root: Path) -> dict[str, list[str]]:
    """Scan all test_*.py files under tests_dir for @pytest.mark.req markers."""
    aggregated: dict[str, list[str]] = {}
    if not tests_dir.is_dir():
        return aggregated
    for py_file in sorted(tests_dir.rglob("test_*.py")):
        rel_path = py_file.relative_to(repo_root).as_posix()
        file_map = collect_req_tests_from_source(py_file.read_text(encoding="utf-8"), rel_path)
        for req_id, test_nodes in file_map.items():
            aggregated.setdefault(req_id, []).extend(test_nodes)
    return {k: sorted(set(v)) for k, v in aggregated.items()}


def render_traceability_markdown(req_to_tests: dict[str, list[str]]) -> str:
    """Render deterministic docs/TRACEABILITY.md content."""
    mvp_entries = [e for e in REQUIREMENT_CATALOG if e.release == "MVP"]
    mvp_covered = sum(1 for e in mvp_entries if req_to_tests.get(e.req_id))
    total_covered = sum(1 for e in REQUIREMENT_CATALOG if req_to_tests.get(e.req_id))
    mvp_pct = (mvp_covered / len(mvp_entries) * 100.0) if mvp_entries else 0.0

    lines: list[str] = [
        "# Матрица прослеживаемости требований (`TRACEABILITY.md`)",
        "",
        "> **Автогенерация (`T-01.2`):** файл формируется скриптом `scripts/generate_traceability.py` по маркерам `@pytest.mark.req(...)`.",
        f"> **Покрытие автотестами:** MVP `{mvp_covered}/{len(mvp_entries)}` ({mvp_pct:.1f}%), всего `{total_covered}/{len(REQUIREMENT_CATALOG)}`.",
        "",
        "| SRS / ADR ID | Краткое содержание | Архитектура (`M*` / `ADR-*`) | Задачи бэклога (`T-*`) | Тесты (`@pytest.mark.req`) | Статус |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for entry in REQUIREMENT_CATALOG:
        tests = req_to_tests.get(entry.req_id, [])
        if tests:
            if len(tests) <= 2:
                tests_cell = ", ".join(f"`{t}`" for t in tests)
            else:
                tests_cell = f"`{tests[0]}`, `{tests[1]}` (+{len(tests) - 2})"
            status = "`Covered`"
        else:
            tests_cell = f"— *(цель: {entry.target_tests})*"
            status = "`Planned`" if entry.release == "MVP" else f"`Planned ({entry.release})`"
        lines.append(
            f"| **{entry.req_id}** | {entry.summary} | {entry.architecture} | "
            f"{entry.backlog_tasks} | {tests_cell} | {status} |"
        )

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or verify docs/TRACEABILITY.md")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check that docs/TRACEABILITY.md matches generated output without writing.",
    )
    args = parser.parse_args(argv)

    req_to_tests = scan_tests_directory(TESTS_DIR, REPO_ROOT)
    rendered = render_traceability_markdown(req_to_tests)

    if args.check:
        current = TRACEABILITY_PATH.read_text(encoding="utf-8") if TRACEABILITY_PATH.is_file() else ""
        if current != rendered:
            print(
                "docs/TRACEABILITY.md is out of date. Run: python3 scripts/generate_traceability.py",
                file=sys.stderr,
            )
            return 1
        print("docs/TRACEABILITY.md is up to date.")
        return 0

    TRACEABILITY_PATH.write_text(rendered, encoding="utf-8")
    print(f"Updated {TRACEABILITY_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
