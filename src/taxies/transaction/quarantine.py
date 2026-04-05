from collections import defaultdict
from datetime import timedelta
from typing import Dict, List

from taxies.transaction.model import ExecutedTransaction, QuarantineEntry, ReconciledLoss, Transaction


RECONCILIATION_TIME = timedelta(weeks=4)

def reconcile_4_week_losses(
    ticker_transactions: List[Transaction], 
    executed_losses: List[ExecutedTransaction]
) -> Dict[ExecutedTransaction, ReconciledLoss]:

    reconciliations = {}
    # Track available shares for every buy in the list
    buy_pool = {t: t.shares for t in ticker_transactions if t.action.is_purchase()}

    for ex_loss in executed_losses:
        # Rule: Only track losses that are specifically LIFO (per Sec 581 requirements)
        # Note: In Ireland, if it's a loss within 4 weeks, it's LIFO by law.
        if not ex_loss.hadLoss:
            continue

        sell_time = ex_loss.sell_transaction.time
        window_end = sell_time + RECONCILIATION_TIME
        shares_needed = ex_loss.executed_shares

        quarantine_history: List[QuarantineEntry] = []

        # Optimization: Start searching from the index right after this sell
        for i in range(ex_loss.sell_transaction_idx + 1, len(ticker_transactions)):
            if shares_needed <= 0:
                break

            t = ticker_transactions[i]

            if not t.action.is_purchase():
                continue

            if t.time > window_end:
                # We will just to the next ex_loss
                break

            available = buy_pool[t]
            if available <= 0:
                continue

            take = min(available, shares_needed)

            quarantine_history.append(QuarantineEntry(buy_transaction=t, shares_consumed=take))

            buy_pool[t] -= take 
            shares_needed -= take

        if quarantine_history:
            reconciliations[ex_loss] = ReconciledLoss(executed_transaction=ex_loss, quarantine_history=quarantine_history)

    return reconciliations


def reconcile_4_week_losses_for_tickers(
        ticker_transactions: Dict[str, List[Transaction]],
        executed_transactions: List[ExecutedTransaction]
) -> Dict[ExecutedTransaction, ReconciledLoss]:
    ticker_executed_transactions: Dict[str, List[ExecutedTransaction]] = defaultdict(list)
    for ex_tr in executed_transactions:
        ticker_executed_transactions[ex_tr.sell_transaction.ticker].append(ex_tr)

    reconciled_executed_transactions: Dict[ExecutedTransaction, ReconciledLoss] = {}
    for ticker, transactions in ticker_transactions.items():
        reconciled_executed_transactions.update(reconcile_4_week_losses(transactions, ticker_executed_transactions[ticker]))

    return reconciled_executed_transactions
