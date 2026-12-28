import json
from contextlib import contextmanager
from types import SimpleNamespace

from aptivi.domain.acquire.discovery import workday_api


def test_workday_transport_uses_shared_budget(monkeypatch):
    employer = {
        "base_url": "https://example.invalid",
        "tenant": "example",
        "site_id": "careers",
    }
    requests = []
    budgets = []

    class Budget:
        def call(self, request):
            return request()

    class Response:
        def read(self):
            return b'{"total": 0, "jobPostings": []}'

    def budget_for(provider):
        budgets.append(provider)

        return Budget()

    @contextmanager
    def opener(request, timeout):
        requests.append((request, timeout))

        yield Response()

    monkeypatch.setattr(workday_api, "budget_for", budget_for)
    transport = SimpleNamespace(open=opener)

    workday_api.workday_search(
        employer,
        "engineer",
        limit=10,
        offset=20,
        opener=transport,
    )
    workday_api.workday_detail(employer, "/job/123", opener=transport)

    assert budgets == ["workday", "workday"]
    search, detail = requests
    assert search[0].get_method() == "POST"
    assert json.loads(search[0].data) == {
        "appliedFacets": {},
        "limit": 10,
        "offset": 20,
        "searchText": "engineer",
    }
    assert detail[0].get_method() == "GET"
    assert detail[0].full_url.endswith("/careers/job/123")
    assert search[1] == detail[1] == 30
