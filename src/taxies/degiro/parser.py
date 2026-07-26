import pathlib
from typing import Any, List, Protocol, cast

import pandas as pd
from pydantic import ValidationError

from taxies.degiro.model import DegiroTransaction
from taxies.transaction.model import Transaction
from taxies.utils.console import console


REPORT_COLUMN_RENAMES = {
    'AutoFX Fee': 'AutoFXFee',
    'Transaction and/or third party fees EUR': 'TransactionOr3rdPartyfees',
    'Reference exchange': 'ReferenceExchange',
    'Local value' : 'LocalValue',
    'Value EUR': 'ValueEUR',
    'Exchange rate': 'ExchangeRate',
    'Total EUR': 'TotalEUR',
}

class DegiroCSvRowProt(Protocol):
    def _asdict(self) -> dict[str, Any]: ...

# Move to class and keep csv contents in memory
# We will need the other actions for other reports, not everything will be a classic transaction
def parse_transactions(path: pathlib.Path) -> List[Transaction]:
    transaction_files = [open(f, 'rb') for f in path.iterdir() if f.is_file()]
    transactions: List[DegiroTransaction] = []
    for f in transaction_files:
        csv = pd.read_csv(f, dtype=str)
        csv.columns.values[8] = 'PriceCurrency'
        csv.columns.values[10] = 'LocalValueCurrency'
        # NOTE: last few indexes are kinda buggy
        csv = csv.rename(columns=REPORT_COLUMN_RENAMES)
        for row in csv.itertuples():
            row = cast(DegiroCSvRowProt, row)
            try:
                transactions.append(DegiroTransaction(**row._asdict()))
            except ValidationError as e:
                console().print(row)
                raise e

    # Post parse validations for sanity
    for tr in transactions:
        if pd.isna(tr.ticker):
            assert(False)

    return[degirotr.to_domain() for degirotr in transactions]