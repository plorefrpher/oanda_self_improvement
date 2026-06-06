import {
  useAccountSummary,
  useOpenTrades,
  useTradesToday,
  useStrategies,
  useServices,
  useTradingStatus,
  usePauseTrading,
  useResumeTrading,
} from '@/api/hooks';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Progress } from '@/components/ui/progress';
import { cn } from '@/lib/utils';

const PIPELINE_STAGES = [
  { key: 'research', label: 'Research' },
  { key: 'build', label: 'Build' },
  { key: 'backtest', label: 'Backtest' },
  { key: 'optimise', label: 'Optimise' },
  { key: 'demo_testing', label: 'Demo' },
  { key: 'live_ready', label: 'Live' },
] as const;

function formatCurrency(value: number, currency = 'USD') {
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
  }).format(value);
}

function drawdownColor(pct: number) {
  if (pct < 10) return 'bg-green-500';
  if (pct <= 15) return 'bg-yellow-500';
  return 'bg-red-500';
}

export default function Dashboard() {
  const { data: account, isLoading: accountLoading } = useAccountSummary();
  const { data: openTradesData } = useOpenTrades();
  const { data: todayData } = useTradesToday();
  const { data: strategies } = useStrategies();
  const { data: services } = useServices();
  const { data: tradingStatus } = useTradingStatus();
  const pauseMutation = usePauseTrading();
  const resumeMutation = useResumeTrading();

  const isPaused = tradingStatus?.is_paused ?? false;
  const trades = openTradesData?.trades ?? [];
  const todayTrades = todayData?.trades ?? [];
  const todayCount = todayData?.count ?? 0;

  const todayWins = todayTrades.filter((t) => (t.pnl ?? 0) > 0).length;
  const todayLosses = todayTrades.filter((t) => (t.pnl ?? 0) < 0).length;
  const todayNetPnl = todayTrades.reduce((sum, t) => sum + (t.pnl ?? 0), 0);

  const stageCounts: Record<string, number> = {};
  for (const stage of PIPELINE_STAGES) {
    stageCounts[stage.key] = 0;
  }
  if (strategies) {
    for (const s of strategies) {
      const key = s.lifecycle_stage?.toLowerCase().replace(/\s+/g, '_');
      if (key in stageCounts) {
        stageCounts[key]++;
      }
    }
  }

  return (
    <div className="p-6 space-y-6">
      {/* Top Row: Account Card + Trading Status */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Account Card */}
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle className="text-lg">Account Overview</CardTitle>
          </CardHeader>
          <CardContent>
            {accountLoading ? (
              <p className="text-sm text-muted-foreground">Loading...</p>
            ) : account ? (
              <div className="space-y-4">
                <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
                  <div>
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">Balance</p>
                    <p className="text-xl font-semibold">
                      {formatCurrency(account.balance, account.currency)}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">NAV</p>
                    <p className="text-xl font-semibold">
                      {formatCurrency(account.nav, account.currency)}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">
                      Unrealised P&L
                    </p>
                    <p
                      className={cn(
                        'text-xl font-semibold',
                        account.unrealised_pnl >= 0 ? 'text-green-600' : 'text-red-600'
                      )}
                    >
                      {formatCurrency(account.unrealised_pnl, account.currency)}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">
                      Margin Used
                    </p>
                    <p className="text-lg font-medium">
                      {formatCurrency(account.margin_used, account.currency)}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">
                      Margin Available
                    </p>
                    <p className="text-lg font-medium">
                      {formatCurrency(account.margin_available, account.currency)}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">
                      Open Trades
                    </p>
                    <p className="text-lg font-medium">{account.open_trade_count}</p>
                  </div>
                </div>

                {/* Drawdown Gauge */}
                <div className="space-y-1">
                  <div className="flex items-center justify-between">
                    <p className="text-xs text-muted-foreground uppercase tracking-wide">
                      Drawdown
                    </p>
                    <span
                      className={cn(
                        'text-sm font-semibold',
                        account.drawdown_pct < 10
                          ? 'text-green-600'
                          : account.drawdown_pct <= 15
                            ? 'text-yellow-600'
                            : 'text-red-600'
                      )}
                    >
                      {account.drawdown_pct.toFixed(1)}%
                    </span>
                  </div>
                  <div className="relative">
                    <Progress
                      value={Math.min(account.drawdown_pct, 20) * 5}
                      className="h-3"
                    />
                    <div
                      className={cn(
                        'absolute inset-0 h-3 rounded-full transition-all',
                        drawdownColor(account.drawdown_pct)
                      )}
                      style={{
                        width: `${Math.min(account.drawdown_pct, 20) * 5}%`,
                      }}
                    />
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Auto-pause at 15% drawdown
                  </p>
                </div>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">Unable to load account data</p>
            )}
          </CardContent>
        </Card>

        {/* Trading Status */}
        <Card>
          <CardHeader>
            <CardTitle className="text-lg">Trading Status</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col items-center gap-4">
            <Badge
              variant={isPaused ? 'destructive' : 'default'}
              className={cn(
                'text-lg px-4 py-2',
                !isPaused && 'bg-green-600 hover:bg-green-700'
              )}
            >
              {isPaused ? 'PAUSED' : 'ACTIVE'}
            </Badge>
            {tradingStatus?.paused_since && isPaused && (
              <p className="text-xs text-muted-foreground">
                Since {new Date(tradingStatus.paused_since).toLocaleString()}
              </p>
            )}
            <Button
              variant={isPaused ? 'default' : 'destructive'}
              size="sm"
              disabled={pauseMutation.isPending || resumeMutation.isPending}
              onClick={() => {
                if (isPaused) {
                  resumeMutation.mutate();
                } else {
                  pauseMutation.mutate();
                }
              }}
            >
              {isPaused ? 'Resume Trading' : 'Pause Trading'}
            </Button>
          </CardContent>
        </Card>
      </div>

      {/* Today's Summary */}
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Today&apos;s Summary</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div className="text-center">
              <p className="text-xs text-muted-foreground uppercase tracking-wide">Trades</p>
              <p className="text-2xl font-bold">{todayCount}</p>
            </div>
            <div className="text-center">
              <p className="text-xs text-muted-foreground uppercase tracking-wide">Wins</p>
              <p className="text-2xl font-bold text-green-600">{todayWins}</p>
            </div>
            <div className="text-center">
              <p className="text-xs text-muted-foreground uppercase tracking-wide">Losses</p>
              <p className="text-2xl font-bold text-red-600">{todayLosses}</p>
            </div>
            <div className="text-center">
              <p className="text-xs text-muted-foreground uppercase tracking-wide">Net P&L</p>
              <p
                className={cn(
                  'text-2xl font-bold',
                  todayNetPnl >= 0 ? 'text-green-600' : 'text-red-600'
                )}
              >
                {formatCurrency(todayNetPnl)}
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Open Positions Table */}
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Open Positions</CardTitle>
        </CardHeader>
        <CardContent>
          {trades.length === 0 ? (
            <p className="text-sm text-muted-foreground py-4 text-center">
              No open positions
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Instrument</TableHead>
                  <TableHead>Direction</TableHead>
                  <TableHead className="text-right">Units</TableHead>
                  <TableHead className="text-right">Entry Price</TableHead>
                  <TableHead className="text-right">SL</TableHead>
                  <TableHead className="text-right">TP</TableHead>
                  <TableHead className="text-right">Unrealised P&L</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {trades.map((trade) => (
                  <TableRow key={trade.trade_id}>
                    <TableCell className="font-medium">{trade.instrument}</TableCell>
                    <TableCell>
                      <Badge
                        variant="outline"
                        className={cn(
                          trade.units > 0
                            ? 'border-green-500 text-green-700'
                            : 'border-red-500 text-red-700'
                        )}
                      >
                        {trade.units > 0 ? 'LONG' : 'SHORT'}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {Math.abs(trade.units).toLocaleString()}
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {trade.price.toFixed(5)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-muted-foreground">
                      {trade.stop_loss?.toFixed(5) ?? '--'}
                    </TableCell>
                    <TableCell className="text-right font-mono text-muted-foreground">
                      {trade.take_profit?.toFixed(5) ?? '--'}
                    </TableCell>
                    <TableCell
                      className={cn(
                        'text-right font-mono font-semibold',
                        trade.unrealised_pnl >= 0 ? 'text-green-600' : 'text-red-600'
                      )}
                    >
                      {formatCurrency(trade.unrealised_pnl)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {/* Strategy Pipeline */}
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Strategy Pipeline</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-center gap-2">
            {PIPELINE_STAGES.map((stage, idx) => (
              <div key={stage.key} className="flex items-center gap-2">
                <div
                  className={cn(
                    'rounded-lg border px-4 py-3 text-center min-w-[90px]',
                    stageCounts[stage.key] > 0
                      ? 'bg-primary/10 border-primary'
                      : 'bg-muted border-border'
                  )}
                >
                  <p className="text-xs text-muted-foreground font-medium">{stage.label}</p>
                  <p
                    className={cn(
                      'text-2xl font-bold',
                      stageCounts[stage.key] > 0 ? 'text-primary' : 'text-muted-foreground'
                    )}
                  >
                    {stageCounts[stage.key]}
                  </p>
                </div>
                {idx < PIPELINE_STAGES.length - 1 && (
                  <span className="text-muted-foreground text-lg font-light select-none">
                    &rarr;
                  </span>
                )}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Service Health Strip */}
      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Service Health</CardTitle>
        </CardHeader>
        <CardContent>
          {services && services.length > 0 ? (
            <div className="flex flex-wrap gap-4">
              {services.map((svc) => {
                const isActive = svc.active_state === 'active';
                return (
                  <div key={svc.name} className="flex items-center gap-2">
                    <span
                      className={cn(
                        'inline-block h-3 w-3 rounded-full',
                        isActive ? 'bg-green-500' : 'bg-red-500'
                      )}
                    />
                    <span className="text-sm">{svc.display_name}</span>
                  </div>
                );
              })}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">No services detected</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
