from __future__ import annotations

from ..schemas import RetirementParameters


def project_retirement(parameters: RetirementParameters) -> dict:
    points: list[dict] = []
    balance = max(0.0, parameters.starting_balance)
    fi_age: int | None = None
    depleted_age: int | None = None
    retirement_balance = 0.0
    target_at_retirement = 0.0

    for age in range(parameters.current_age, parameters.end_age + 1):
        years_from_now = age - parameters.current_age
        annual_spending = parameters.annual_spending * (
            (1 + parameters.inflation_rate) ** years_from_now
        )
        retirement_income = (
            parameters.social_security_annual
            if age >= parameters.social_security_age
            else 0
        )
        portfolio_spending = max(0.0, annual_spending - retirement_income)
        target = portfolio_spending / parameters.withdrawal_rate

        if fi_age is None and balance >= target:
            fi_age = age
        if age == parameters.retirement_age:
            retirement_balance = balance
            target_at_retirement = target
        points.append(
            {
                "age": age,
                "balance": round(balance, 2),
                "annual_spending": round(annual_spending, 2),
                "retirement_income": round(retirement_income, 2),
                "target_nest_egg": round(target, 2),
            }
        )
        if age == parameters.end_age:
            break
        balance *= 1 + parameters.annual_return
        if age < parameters.retirement_age:
            balance += parameters.annual_contribution
        else:
            balance -= portfolio_spending
        if balance <= 0:
            balance = 0
            depleted_age = depleted_age or age + 1

    return {
        "points": points,
        "fi_age": fi_age,
        "depleted_age": depleted_age,
        "retirement_balance": round(retirement_balance, 2),
        "ending_balance": round(balance, 2),
        "target_at_retirement": round(target_at_retirement, 2),
    }
