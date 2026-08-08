from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

AccountKind = Literal["asset", "liability"]
AccountType = Literal[
    "checking",
    "savings",
    "credit_card",
    "taxable_brokerage",
    "roth_ira",
    "traditional_ira",
    "401k",
    "mortgage",
    "loan",
    "property",
    "other",
]


class AccountCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    institution: str = Field(default="", max_length=100)
    account_type: AccountType
    account_kind: AccountKind = "asset"
    tax_treatment: Literal["taxable", "tax_deferred", "tax_free"] = "taxable"
    currency: str = Field(default="USD", min_length=3, max_length=3)


class AccountUpdate(AccountCreate):
    balance: float | None = Field(default=None, ge=0)
    balance_date: str | None = None


class SnapshotCreate(BaseModel):
    date: str
    value: float
    source: str = "manual"


class ManualTransactionCreate(BaseModel):
    account_id: str = Field(min_length=1)
    date: str
    amount: float = Field(gt=0)
    direction: Literal["expense", "income"] = "expense"
    payee: str = Field(default="", max_length=160)
    group: str = Field(default="Other", min_length=1, max_length=80)
    notes: str = Field(default="", max_length=500)


class ManualTransactionUpdate(BaseModel):
    account_id: str | None = Field(default=None, min_length=1)
    date: str | None = None
    amount: float | None = Field(default=None, gt=0)
    direction: Literal["expense", "income"] | None = None
    payee: str | None = Field(default=None, max_length=160)
    group: str | None = Field(default=None, min_length=1, max_length=80)
    notes: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_a_change(self) -> ManualTransactionUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide at least one transaction field to update.")
        return self


class RetirementParameters(BaseModel):
    current_age: int = Field(ge=18, le=90)
    retirement_age: int = Field(ge=18, le=100)
    end_age: int = Field(default=95, ge=40, le=120)
    starting_balance: float = Field(ge=0)
    annual_contribution: float = Field(default=0, ge=0)
    annual_spending: float = Field(default=0, ge=0)
    annual_return: float = Field(default=0.06, ge=-0.5, le=0.5)
    inflation_rate: float = Field(default=0.025, ge=-0.1, le=0.2)
    withdrawal_rate: float = Field(default=0.04, gt=0, le=0.2)
    social_security_annual: float = Field(default=0, ge=0)
    social_security_age: int = Field(default=67, ge=50, le=100)

    @model_validator(mode="after")
    def validate_age_order(self) -> RetirementParameters:
        if self.retirement_age < self.current_age:
            raise ValueError("Retirement age must be at or after current age.")
        if self.end_age < self.retirement_age:
            raise ValueError("End age must be at or after retirement age.")
        return self


class ScenarioCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    parameters: RetirementParameters


class SimpleFinSetup(BaseModel):
    setup_token: str = Field(min_length=1, max_length=8192)


class SimpleFinLinkAccount(BaseModel):
    external_id: str = Field(min_length=1, max_length=512)
    account_type: Literal["checking", "savings", "credit_card", "other"]


class SimpleFinLinkRequest(BaseModel):
    accounts: list[SimpleFinLinkAccount] = Field(min_length=1, max_length=100)
