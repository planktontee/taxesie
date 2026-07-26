from datetime import datetime
from decimal import Decimal
from functools import cache
import math
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field, field_validator, model_validator

from taxies.transaction.model import ActionType, Transaction


class TradeRepublicTransaction(BaseModel, frozen=True):
    action: ActionType
    time: datetime
    ticker: str
    name: str = Field(alias='Product')
    shares: Decimal
    price: Decimal
    price_per_share_currency: str = Field('PriceCurrency')
    fx_rate: Decimal = Field(alias='ExchangeRate')
    fx_fee: Decimal
    transaction_fee: Decimal
    raw_target_fx_currency: str = 'EUR'
    raw_total: Decimal = Field(alias='TotalEUR', exclude=True)

    @model_validator(mode='before')
    @classmethod
    def prepare_input_data(cls, data: Any) -> Any:
        assert isinstance(data, dict)

        # 1. Fix Date format (24.11.2025 -> 24-11-2025)
        date_raw = data.get('Date', '')
        date_str = date_raw.replace('.', '-')
        time_str = data.get('Time', '00:00')
        data['time'] = datetime.strptime(f"{date_str} {time_str}", "%d-%m-%Y %H:%M")

        # 2. Basic cleaning
        data['ticker'] = str(data.get('ticker', '')).strip()
        if 'PriceCurrency' not in data:
            data['PriceCurrency'] = data.get('Currency', 'EUR')
            
        return data

    @model_validator(mode='before')
    @classmethod
    def calculate_price_and_action(cls, data: Any) -> Any:
        assert isinstance(data, dict)
        
        def to_dec(val):
            if val is None or pd.isna(val) or str(val).strip() == '':
                return Decimal('0')
            return Decimal(str(val).replace(',', ''))

        quantity = abs(to_dec(data.get('Quantity', '0')))
        market_value = abs(to_dec(data.get('MarketValue', '0')))
        
        # Calculate Price per Share: Market Value / Quantity
        if quantity != 0:
            data['price'] = market_value / quantity
        else:
            data['price'] = Decimal('0')

        # Determine Action
        tx_type = str(data.get('Transaction', '')).lower()
        data['action'] = ActionType.SELL if 'sell' in tx_type else ActionType.BUY
        
        data['shares'] = quantity
        return data

    @model_validator(mode='before')
    @classmethod
    def normalize_fees_and_total(cls, data: Any) -> Any:
        assert isinstance(data, dict)
        data['fx_fee'] = Decimal('0')
        data['transaction_fee'] = Decimal('0')
        
        # TotalEUR in this report is usually Net Amount
        # If it's missing or 0, we treat MarketValue as the total
        total = abs(Decimal(str(data.get('TotalEUR', '0')).replace(',', '')))
        if total == 0:
            total = abs(Decimal(str(data.get('MarketValue', '0')).replace(',', '')))
        data['TotalEUR'] = total
        
        return data

    @field_validator('fx_rate', mode='before')
    @classmethod
    def normalize_fx(cls, v: Any) -> Decimal:
        if v is None or pd.isna(v) or str(v).strip() == '': 
            return Decimal('1')
        return Decimal(str(v).replace(',', ''))

    @field_validator('fx_rate', mode='after')
    @classmethod
    def transform_to_reciprocal(cls, v: Decimal) -> Decimal:
        return Decimal('1') / v if v != 0 else Decimal('1')

    @model_validator(mode='after')
    def audit_total(self) -> 'TradeRepublicTransaction':
        # Now that price is derived, this should stay consistent
        calculated = round(self.shares * self.price, 2)
        reported = round(self.raw_total, 2)
        
        if not math.isclose(float(calculated), float(reported), abs_tol=0.05):
            raise ValueError(f"Audit failed for {self.ticker}: Calc {calculated} vs Reported {reported}")
        return self

    @cache
    def to_domain(self) -> Transaction:
        return Transaction(
            action=self.action,
            time=self.time,
            ticker=self.ticker,
            name=self.name,
            shares=self.shares,
            price=self.price,
            fx_rate=self.fx_rate,
            fx_fee=self.fx_fee,
            finra_fee=Decimal('0'),
            stamp_duty_fee=Decimal('0'),
            transaction_fee=self.transaction_fee,
            tax_withholding=Decimal('0')
        )
