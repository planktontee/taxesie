from collections import defaultdict
import pathlib
from typing import Any, Dict, List, Protocol, cast

import pandas as pd
from pydantic import ValidationError

from taxies.trading212.model import T212ActionType, T212Transaction
from taxies.transaction.model import Transaction


class Trading212CSvRowProt(Protocol):
    Action: str
    Ticker: str
    def _asdict(self) -> dict[str, Any]: ...


EMPTY_TICKER_ACTIONS = [T212ActionType.DEPOSIT, T212ActionType.INTEREST_ON_CASH, T212ActionType.WITHDRAWAL, T212ActionType.LENDING_INTEREST, T212ActionType.RESULT_ADJUSTMENT]
DIVIDEND_ACTIONS = [T212ActionType.DIVIDEND, T212ActionType.DIVIDEND_MANUFACTURED]
EXCLUDED_TEMP = [
    # T212ActionType.CFD_SELL,
    # T212ActionType.CFD_BUY
]

REPORT_COLUMN_RENAMES = {
    'No. of shares': 'NoOfShares',
    'Price / share': 'PricePerShare',
    'Currency (Price / share)': 'CurrencyPricePerShare',
    'Exchange rate': 'ExchangeRate',
    'Currency (Result)': 'CurrencyResult',
    'Currency (Total)': 'CurrencyTotal',
    'Withholding tax': 'WithholdingTax',
    'Currency (Withholding tax)': 'CurrencyWithholdingTax',
    'Stamp duty reserve tax': 'StampDutyReserveTax',
    'Currency (Stamp duty reserve tax)': 'CurrencyStampDutyReserveTax',
    'Transaction fee': 'TransactionFee',
    'Finra fee': 'FinraFee',
    'Currency conversion fee': 'CurrencyConversionFee',
    'Currency (Currency conversion fee)': 'CurrencyConversionFeeCurrency',
    'Currency (Transaction fee)': 'TransactionFeeCurrency',
    'Currency (Finra fee)': 'FinraFeeCurrency'
}

# Move to class and keep csv contents in memory
# We will need the other actions for other reports, not everything will be a classic transaction
def parse_transactions(path: pathlib.Path) -> List[Transaction]:
    transaction_files = [open(f, 'rb') for f in path.iterdir() if f.is_file()]
    transactions: List[T212Transaction] = []
    for f in transaction_files:
        csv = pd.read_csv(f)
        csv = csv.rename(columns=REPORT_COLUMN_RENAMES)
        for row in csv.itertuples():
            row = cast(Trading212CSvRowProt, row)
            if row.Action not in EMPTY_TICKER_ACTIONS and row.Action not in DIVIDEND_ACTIONS and row.Action not in EXCLUDED_TEMP:
                try:
                    transactions.append(T212Transaction(**row._asdict()))
                except ValidationError as e:
                    print(row)
                    raise e

    # Post parse validations for sanity
    for tr in transactions:
        if pd.isna(tr.ticker):
            assert(False)

        # This is just here for me to see if I can find a transaction (buy/sell)
        # with tax withholding
        if tr.tax_withholding is not None:
            assert(False)

    return[t212tr.to_domain() for t212tr in transactions]