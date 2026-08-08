# Hermes transaction tools

This local MCP server lets a Hermes messaging agent read transaction history and record completed
purchases in Local Finance.

It exposes only five tools:

- `list_spending_accounts` returns eligible account names without balances.
- `read_transactions` searches transaction history by account, date, category, or text.
- `add_expense` creates one expense in the transaction ledger.
- `edit_transaction` changes a manually created transaction selected by ID.
- `delete_transaction` deletes a manually created transaction selected by ID and requires an
  explicit confirmation flag.

The integration intentionally cannot create income or transfers, edit balances, write snapshots,
change holdings, modify synced provider transactions, or change net-worth and retirement data. It
communicates with the existing Local Finance API over the host's loopback interface and opens no
listening port.

## Example message

> I spent $18.42 at Example Cafe for lunch today on Demo Card.

Hermes can categorize that as Dining and call `add_expense`. If the account is missing or ambiguous,
the tool returns the eligible account names so Hermes can ask which one to use.

## Configuration

The default Local Finance URL is `http://127.0.0.1:8088`. For isolated testing, it can be overridden
with `LOCAL_FINANCE_URL`, but the server rejects every non-loopback host.

The integration contains no usernames, home-directory paths, account names, credentials, or other
installation-specific values. Hermes stores the resolved command path in its own
`~/.hermes/config.yaml`, outside this repository. The MCP Python dependency is documented in the
neighboring `requirements.txt`; standard Hermes installations already include it.

From the Local Finance repository, register it with a standard local Hermes installation:

```bash
HERMES_AGENT_DIR="$HOME/.hermes/hermes-agent"
"$HERMES_AGENT_DIR/venv/bin/hermes" mcp add local-finance-expenses \
  --command "$HERMES_AGENT_DIR/venv/bin/python" \
  --args "$(pwd)/integrations/hermes/local_finance_mcp.py"
"$HERMES_AGENT_DIR/venv/bin/hermes" mcp test local-finance-expenses
"$HERMES_AGENT_DIR/venv/bin/hermes" gateway restart
```

Choose all five tools when prompted. A gateway restart starts a fresh messaging session with the
new tools available.
