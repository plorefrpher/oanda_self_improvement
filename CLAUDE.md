# Trading System — Agent Rules

## ABSOLUTE RESTRICTIONS
- NEVER execute trades on the live account — demo only
- NEVER change risk parameters (max_position_size, max_drawdown, leverage) without human approval
- NEVER modify API keys, credentials, or account settings
- NEVER push directly to main branch — always use feature branches
- ALWAYS run full test suite before committing
- ALWAYS attach SL/TP at order creation

## Architecture
- Python 3.11+, asyncio trading engine, oandapyV20 for OANDA API
- Claude Agent SDK for supervisor/agent orchestration
- SQLite for trade storage, structlog for JSON logging
- Strategy code in strategies/, agent definitions in agents/
- All config in config/, all MCP servers in mcp_servers/

## Strategy Lifecycle
- Strategies progress: RESEARCH → BUILD → BACKTEST → OPTIMISE → DEMO TESTING → LIVE READY
- Promotions to Demo Testing and Live Ready require human approval
- Retirements of Demo Testing / Live Ready strategies require human approval
- Parameter tweaks within bounds (EMA ±5, ATR ±0.3) auto-approved

## Risk Rules
- Max 2% risk per trade per strategy
- Max 6% total portfolio risk across all strategies
- Max 15% drawdown triggers automatic pause
- No more than 50% exposure on a single pair
- Minimum 3 strategies in Demo Testing or Live Ready

## Code Standards
- All strategies implement the BaseStrategy interface
- structlog for all logging (JSON format)
- Type hints on all public functions
- Config in YAML files, never hardcoded
