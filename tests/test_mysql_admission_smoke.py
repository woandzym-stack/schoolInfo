import os

import pytest

from scripts.smoke_weekly_reports import main


@pytest.mark.skipif(os.getenv("RUN_MYSQL_SMOKE") != "1", reason="仅在显式 RUN_MYSQL_SMOKE=1 时操作本地 MySQL")
def test_mysql_weekly_report_http_workflow():
    main()
