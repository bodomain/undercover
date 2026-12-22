"""Tests of the calculate_payout operation."""

LINE = {"description": "A line", "amount": 100.0, "kind": "expense"}


def calculate(client, policy_id, benefit, lines, paid_by_others=0.0):
    return client.post(
        "/api/payout",
        json={
            "policy_id": policy_id,
            "benefit": benefit,
            "lines": lines,
            "paid_by_others": paid_by_others,
        },
    )


def test_works_out_a_payout_with_the_rules(client):
    response = calculate(
        client,
        "POL-2007",
        "baggage",
        [
            {"description": "Hard-shell suitcase", "amount": 239.99, "kind": "item"},
            {
                "description": "Three T-shirts",
                "amount": 74.97,
                "quantity": 3,
                "kind": "item",
            },
        ],
        paid_by_others=100.0,
    )
    assert response.json() == {
        "calculation": [
            {"step": "Hard-shell suitcase, limited to $150.00", "amount": 150.0},
            {"step": "Three T-shirts", "amount": 74.97},
            {"step": "Less what others have paid or refunded", "amount": -100.0},
            {"step": "Less the deductible", "amount": -100.0},
        ],
        "payout": 24.97,
        "needs_sign_off": False,
    }


def test_electronics_plus_raises_the_per_item_limit(client):
    response = calculate(
        client,
        "POL-2009",
        "baggage",
        [
            {"description": "Laptop", "amount": 1899.0, "kind": "electronics"},
            {"description": "Leather jacket", "amount": 389.0, "kind": "item"},
        ],
    )
    result = response.json()
    assert result["calculation"] == [
        {"step": "Laptop, limited to $1,200.00", "amount": 1200.0},
        {"step": "Leather jacket, limited to $300.00", "amount": 300.0},
        {"step": "Less the deductible", "amount": -50.0},
    ]
    assert result["payout"] == 1450.0
    assert result["needs_sign_off"] is True


def test_cash_is_capped_at_100_in_all(client):
    response = calculate(
        client,
        "POL-2015",
        "baggage",
        [
            {"description": "Cash in the safe", "amount": 90.0, "kind": "cash"},
            {"description": "Cash in a wallet", "amount": 60.0, "kind": "cash"},
        ],
    )
    assert response.json()["calculation"] == [
        {"step": "Cash, up to $100 in all", "amount": 100.0}
    ]


def test_hotel_rooms_and_meals_follow_the_travelers_and_the_delay(client):
    response = calculate(
        client,
        "POL-2023",
        "trip_delay",
        [
            {
                "description": "Hotel by the airport",
                "amount": 1000.0,
                "kind": "hotel",
                "nights": 2,
            },
            {
                "description": "Meals while waiting",
                "amount": 300.0,
                "kind": "meals_without_receipts",
                "hours": 30,
            },
        ],
    )
    result = response.json()
    assert result["calculation"] == [
        {"step": "Hotel by the airport, limited to $700.00", "amount": 700.0},
        {"step": "Meals while waiting, limited to $140.00", "amount": 140.0},
    ]
    assert result["payout"] == 840.0


def test_trip_cancellation_is_capped_at_the_trip_cost(client):
    response = calculate(
        client,
        "POL-2002",
        "trip_cancellation",
        [
            {
                "description": "Prepaid flights and hotel",
                "amount": 4000.0,
                "kind": "expense",
            }
        ],
    )
    result = response.json()
    assert result["calculation"] == [
        {"step": "Prepaid flights and hotel", "amount": 4000.0},
        {"step": "Less the amount over the maximum of $2,650", "amount": -1350.0},
    ]
    assert result["payout"] == 2650.0
    assert result["needs_sign_off"] is True


def test_a_payout_at_the_approval_limit_needs_no_sign_off(client):
    response = calculate(
        client,
        "POL-2002",
        "trip_cancellation",
        [
            {
                "description": "Prepaid flights and hotel",
                "amount": 1000.0,
                "kind": "expense",
            }
        ],
    )
    assert response.json() == {
        "calculation": [{"step": "Prepaid flights and hotel", "amount": 1000.0}],
        "payout": 1000.0,
        "needs_sign_off": False,
    }


def test_nothing_is_left_to_pay_when_others_have_paid_it_all(client):
    response = calculate(
        client,
        "POL-2007",
        "baggage",
        [{"description": "A stolen coat", "amount": 100.0, "kind": "item"}],
        paid_by_others=500.0,
    )
    result = response.json()
    assert result["calculation"][-1] == {
        "step": "Nothing is left to pay",
        "amount": 400.0,
    }
    assert result["payout"] == 0.0


def test_an_unknown_policy_is_not_found(client):
    assert calculate(client, "POL-9999", "baggage", [LINE]).status_code == 404


def test_an_unknown_benefit_or_kind_is_refused(client):
    assert calculate(client, "POL-2007", "pet_care", [LINE]).status_code == 422
    line = {**LINE, "kind": "pet"}
    assert calculate(client, "POL-2007", "baggage", [line]).status_code == 422
