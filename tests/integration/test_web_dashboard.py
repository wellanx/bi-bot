"""Integration tests for Telegram Mini App web dashboard assets and DEC-09 compliance (T-08.6).

Covers FR-013, FR-014, BR-002, DEC-09.
"""

from __future__ import annotations

import unittest

from engine.interfaces.api.app import WEB_ASSETS_DIR
from tests.markers import pytest


class TestWebDashboardAssets(unittest.TestCase):
    @pytest.mark.req("FR-013", "FR-014", "BR-002")
    def test_web_dashboard_files_and_dec09_hygiene(self) -> None:
        html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
        css = (WEB_ASSETS_DIR / "styles.css").read_text(encoding="utf-8")
        js = (WEB_ASSETS_DIR / "app.js").read_text(encoding="utf-8")
        combined = html + "\n" + css + "\n" + js

        # 1. All 5 approved navigation tabs present
        for tab in ("сегодня", "тренировка", "питание", "восстановление", "профиль"):
            self.assertIn(f">{tab}<", html)

        # 2. Workout input form appears BEFORE strength chart
        self.assertLess(html.index('id="btn-log-set"'), html.index('id="svg-strength"'))

        # 3. Separate fat & carb inputs on nutrition screen
        self.assertIn('id="nutr-fat"', html)
        self.assertIn('id="nutr-carb"', html)

        # 4. Full 0-10 pain scale & 1-5 stress input on recovery screen
        self.assertIn('id="chk-stress"', html)
        self.assertIn('data-val="10">10<', html)

        # 5. Native browser number spinners suppressed
        self.assertIn("-webkit-inner-spin-button", css)
        self.assertIn("appearance: textfield", css)

        # 6. Zero internal machine codes, algorithm names, or forbidden composite readiness score
        for forbidden in (
            "active_adaptive",
            "reds_pause_stabilization",
            "quarantined_outlier",
            "CUSUM",
            "PELT",
            "высокая точность",
            "readiness_score",
        ):
            self.assertNotIn(forbidden, combined)

        # 7. Exact linear Y-axis scaling function exists in app.js
        self.assertIn("function mapY(", js)


if __name__ == "__main__":
    unittest.main()
