from backend.app.schemas import RetirementParameters
from backend.app.services.retirement import project_retirement


def test_retirement_projection_contributes_then_withdraws():
    projection = project_retirement(
        RetirementParameters(
            current_age=40,
            retirement_age=42,
            end_age=44,
            starting_balance=100_000,
            annual_contribution=10_000,
            annual_spending=20_000,
            annual_return=0,
            inflation_rate=0,
            withdrawal_rate=0.04,
            social_security_annual=0,
            social_security_age=67,
        )
    )

    assert [point["balance"] for point in projection["points"]] == [
        100_000,
        110_000,
        120_000,
        100_000,
        80_000,
    ]
    assert projection["retirement_balance"] == 120_000
