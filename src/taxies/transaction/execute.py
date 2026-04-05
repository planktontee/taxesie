from collections import defaultdict
from datetime import timedelta
from typing import Dict, List, cast

from taxies.transaction.model import CompletedTransaction, ExecutedTransaction, PartialTransaction, TaxMode, Transaction, TransactionState, UntouchedTransaction


LIFO_TIME = timedelta(weeks=4)

# This loop assumes transactions are sorted
def close_purchase(
    v: List[Transaction],
    idx: int,
    transaction_state: Dict[Transaction, TransactionState],
    is_fifo_only: bool = False
):
    sell_transaction = v[idx]
    # this enforces FIFO only, this is needed to calculate Exit Tax
    tax_mode = TaxMode.LIFO if not is_fifo_only else TaxMode.FIFO
    i = idx - 1 if not is_fifo_only else 0
    reminder = sell_transaction.shares
    visited = 0
    while visited < idx:
        if reminder <= 0:
            break

        transaction = v[i]
        if not transaction.action.is_purchase():
            visited += 1
            if tax_mode == TaxMode.LIFO:
                i -= 1
            else:
                i += 1
            continue

        state = transaction_state[transaction]
        if isinstance(state, CompletedTransaction):
            visited += 1
            if tax_mode == TaxMode.LIFO:
                i -= 1
            else:
                i += 1
            continue

        if tax_mode == TaxMode.LIFO and sell_transaction.time - transaction.time > LIFO_TIME:
            tax_mode = TaxMode.FIFO
            i = 0
            # we dont visit this guy, we leave it for later
            continue

        if isinstance(state, UntouchedTransaction):
            new_reminder = reminder - transaction.shares
            if new_reminder >= 0:
                transaction_state[transaction] = CompletedTransaction(
                    history=[
                        ExecutedTransaction(
                            executed_shares=transaction.shares,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ]
                )
            else:
                state_shares = transaction.shares - reminder
                transaction_state[transaction] = PartialTransaction(
                    history=[
                        ExecutedTransaction(
                            executed_shares=reminder,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ],
                    shares=state_shares
                )
            reminder = new_reminder
        else:
            state = cast(PartialTransaction, state)
            new_reminder = reminder - state.shares
            if new_reminder >= 0:
                transaction_state[transaction] = CompletedTransaction(
                    history=[
                        *state.history,
                        ExecutedTransaction(
                            executed_shares=state.shares,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ]
                )
            else:
                state_shaes = state.shares - reminder
                transaction_state[transaction] = PartialTransaction(
                    history=[
                        *state.history,
                        ExecutedTransaction(
                            executed_shares=reminder,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ],
                    shares=state_shaes
                )
            reminder = new_reminder

        if tax_mode == TaxMode.LIFO:
            i -= 1
        else:
            i += 1
        visited += 1


def close_purchases(
    ticker_transactions: Dict[str, List[Transaction]],
    is_fifo_only: bool = False,
) -> Dict[Transaction, TransactionState]:
    transaction_states: Dict[Transaction, TransactionState] = defaultdict(UntouchedTransaction)
    for k, v in ticker_transactions.items():
        for i in range(len(v)):
            transaction = v[i]
            if transaction.action.is_sell():
                close_purchase(v, i, transaction_states, is_fifo_only=is_fifo_only)
    return transaction_states