import uuid

import pytest

from modules.sales.models import HeldBasket, Sale

pytestmark = pytest.mark.django_db
URL = "/api/v2/sales/held/"


def payload(branch, product):
    return {
        "branch": str(branch.pk),
        "save": str(uuid.uuid4()),
        "lines": [{"id": str(product.pk), "barcode": "001", "quantity": 2}],
    }


def test_survives_relogin_and_recall_preserves_history(
    authenticated_client, cashier, product, branch, other_cashier
):
    client = authenticated_client
    body = payload(branch, product)
    query = {"branch": body["branch"]}
    for _ in range(2):
        response = client.post(URL, body, format="json")
        assert response.status_code == 200, response.data
    assert HeldBasket.objects.count() == 1
    client.force_authenticate(user=other_cashier)
    other = client.get(URL, query)
    assert other.status_code == 403 or other.data["results"] == []
    client.force_authenticate(user=cashier)
    assert client.get(URL, query).data["results"][0]["id"] == body["save"]
    recall = {**query, "recall": body["save"]}
    assert client.post(URL, recall, format="json").data["results"] == []
    assert client.post(URL, recall, format="json").status_code == 409
    history = client.get(URL, {**query, "history": "true"}).data["results"]
    assert history[0]["lines"][0]["barcode"] == "001"
    assert history[0]["recalled"]
    assert Sale.objects.count() == 0


def test_bad_swap_keeps_original_and_forbids_wrong_branch(
    authenticated_client, product, branch, other_branch
):
    client = authenticated_client
    body = payload(branch, product)
    assert client.post(URL, body, format="json").status_code == 200
    swap = payload(branch, product)
    swap["recall"] = body["save"]
    swap["lines"][0]["id"] = str(uuid.uuid4())
    assert client.post(URL, swap, format="json").status_code == 400
    assert HeldBasket.objects.get().recalled_at is None
    other = payload(other_branch, product)
    assert client.post(URL, other, format="json").status_code == 403
