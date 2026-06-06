import { useState } from 'react'
import { useParams, Link } from 'react-router-dom'
import {
  ArrowLeft,
  ArrowUpCircle,
  XCircle,
  Loader2,
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Check,
  Minus,
} from 'lucide-react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  useStrategy,
  usePromoteStrategy,
  useRetireStrategy,
  useStrategyVersions,
  useReviveStrategy,
  usePairBreakdown,
} from '@/api/hooks'

const STAGE_ORDER = [
  'research',
  'build',
  'backtest',
  'optimise',
  'demo_testing',
  'live_ready',
] as const

const STAGE_LABELS: Record<string, string> = {
  research: 'Research',
  build: 'Build',
  backtest: 'Backtest',
  optimise: 'Optimise',
  demo_testing: 'Demo Testing',
  live_ready: 'Live Ready',
  retired: 'Retired',
}

function stageBadgeClass(stage: string): string {
  switch (stage) {
    case 'research':
    case 'build':
      return 'bg-slate-100 text-slate-700 border-slate-200'
    case 'backtest':
    case 'optimise':
      return 'bg-blue-100 text-blue-700 border-blue-200'
    case 'demo_testing':
      return 'bg-amber-100 text-amber-700 border-amber-200'
    case 'live_ready':
      return 'bg-emerald-100 text-emerald-700 border-emerald-200'
    case 'retired':
      return 'bg-red-100 text-red-700 border-red-200'
    default:
      return 'bg-slate-100 text-slate-700 border-slate-200'
  }
}

function familyBadgeClass(family: string): string {
  switch (family) {
    case 'trend_following':
      return 'bg-blue-100 text-blue-700 border-blue-200'
    case 'mean_reversion':
      return 'bg-purple-100 text-purple-700 border-purple-200'
    case 'breakout':
      return 'bg-orange-100 text-orange-700 border-orange-200'
    default:
      return 'bg-slate-100 text-slate-600 border-slate-200'
  }
}

function nextStage(current: string): string {
  const idx = STAGE_ORDER.indexOf(current as typeof STAGE_ORDER[number])
  if (idx === -1 || idx >= STAGE_ORDER.length - 1) return current
  return STAGE_ORDER[idx + 1]
}

function fmt(v: unknown): string {
  if (v == null) return '-'
  const n = Number(v)
  if (isNaN(n)) return String(v)
  return n.toFixed(2)
}

function fmt3(v: unknown): string {
  if (v == null) return '-'
  const n = Number(v)
  if (isNaN(n)) return String(v)
  return n.toFixed(3)
}

function pct(v: unknown): string {
  if (v == null) return '-'
  const n = Number(v)
  if (isNaN(n)) return String(v)
  return (n * 100).toFixed(1) + '%'
}

interface MetricRowProps {
  label: string
  value: string
  warn?: boolean
}

function MetricRow({ label, value, warn }: MetricRowProps) {
  return (
    <div className="flex items-center justify-between py-2 border-b border-slate-100 last:border-0">
      <span className="text-sm text-slate-600">{label}</span>
      <span className={`text-sm font-medium tabular-nums ${warn ? 'text-amber-600' : 'text-slate-900'}`}>
        {value}
        {warn && <AlertTriangle className="ml-1.5 inline h-3.5 w-3.5 text-amber-500" />}
      </span>
    </div>
  )
}

function diverges(backtest: unknown, live: unknown): boolean {
  if (backtest == null || live == null) return false
  const bt = Number(backtest)
  const lv = Number(live)
  if (isNaN(bt) || isNaN(lv) || bt === 0) return false
  return Math.abs((lv - bt) / bt) > 0.3
}

const PAGE_SIZE = 15

export default function StrategyDetail() {
  const { id } = useParams<{ id: string }>()
  const numId = Number(id) || 0
  const { data, isLoading, error } = useStrategy(numId)
  const promote = usePromoteStrategy()
  const retire = useRetireStrategy()
  const { data: versions } = useStrategyVersions(numId)
  const revive = useReviveStrategy()
  const { data: pairBreakdown } = usePairBreakdown(numId)

  const [promoteOpen, setPromoteOpen] = useState(false)
  const [retireOpen, setRetireOpen] = useState(false)
  const [retireReason, setRetireReason] = useState('')
  const [tradePage, setTradePage] = useState(0)

  // The detail endpoint returns a rich object
  const s = data as Record<string, unknown> | undefined

  const lifecycleStage = String(s?.lifecycle_stage ?? '')
  const isRetired = lifecycleStage === 'retired'
  const name = String(s?.name ?? 'Strategy')
  const family = String(s?.family ?? '')
  const pairs = (s?.pairs as string[]) ?? []
  const parameters = (s?.parameters as Record<string, unknown>) ?? {}
  const pairParameters = (s?.pair_parameters as Record<string, Record<string, unknown>>) ?? {}
  const trades = (s?.recent_trades as Record<string, unknown>[]) ?? []

  const currentIdx = STAGE_ORDER.indexOf(lifecycleStage as typeof STAGE_ORDER[number])
  const availableStages = STAGE_ORDER.slice(currentIdx + 1)
  const [toStage, setToStage] = useState('')

  // Reset toStage when data loads
  const defaultToStage = lifecycleStage ? nextStage(lifecycleStage) : ''
  const effectiveToStage = toStage || defaultToStage

  // Pagination for trades
  const totalPages = Math.max(1, Math.ceil(trades.length / PAGE_SIZE))
  const pagedTrades = trades.slice(tradePage * PAGE_SIZE, (tradePage + 1) * PAGE_SIZE)

  const hasCpcv = s?.cpcv_deflated_sharpe != null

  function handlePromote() {
    promote.mutate(
      { id: numId, toStage: effectiveToStage },
      { onSuccess: () => setPromoteOpen(false) }
    )
  }

  function handleRetire() {
    retire.mutate(
      { id: numId, reason: retireReason },
      {
        onSuccess: () => {
          setRetireOpen(false)
          setRetireReason('')
        },
      }
    )
  }

  if (isLoading) {
    return (
      <>
        <Header title="Strategy Detail" />
        <div className="flex items-center justify-center py-24">
          <Loader2 className="h-8 w-8 animate-spin text-slate-400" />
        </div>
      </>
    )
  }

  if (error || !s) {
    return (
      <>
        <Header title="Strategy Detail" />
        <div className="p-6">
          <Card>
            <CardContent className="py-8 text-center text-sm text-red-500">
              {error ? `Failed to load strategy: ${(error as Error).message}` : 'Strategy not found'}
            </CardContent>
          </Card>
        </div>
      </>
    )
  }

  return (
    <>
      <Header title="Strategy Detail" />
      <div className="p-6 space-y-6">
        {/* Back link + header */}
        <div className="flex items-center gap-4">
          <Link to="/strategies">
            <Button variant="ghost" size="sm" className="gap-1">
              <ArrowLeft className="h-4 w-4" />
              Back
            </Button>
          </Link>
        </div>

        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <h2 className="text-2xl font-bold text-slate-900">{name}</h2>
            <Badge variant="outline" className={familyBadgeClass(family)}>
              {family.replace(/_/g, ' ')}
            </Badge>
            <Badge variant="outline" className={stageBadgeClass(lifecycleStage)}>
              {STAGE_LABELS[lifecycleStage] ?? lifecycleStage}
            </Badge>
          </div>

          {isRetired && (
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                className="gap-1.5"
                onClick={() => revive.mutate(numId)}
                disabled={revive.isPending}
              >
                {revive.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Revive Strategy'}
              </Button>
            </div>
          )}

          {!isRetired && (
            <div className="flex items-center gap-2">
              {/* Promote dialog */}
              <Dialog open={promoteOpen} onOpenChange={setPromoteOpen}>
                <DialogTrigger asChild>
                  <Button variant="outline" size="sm" className="gap-1.5">
                    <ArrowUpCircle className="h-4 w-4" />
                    Promote
                  </Button>
                </DialogTrigger>
                <DialogContent>
                  <DialogHeader>
                    <DialogTitle>Promote {name}</DialogTitle>
                  </DialogHeader>
                  <div className="space-y-4 py-2">
                    <div className="space-y-2">
                      <label className="text-sm font-medium">Current stage</label>
                      <Badge variant="outline" className={stageBadgeClass(lifecycleStage)}>
                        {STAGE_LABELS[lifecycleStage] ?? lifecycleStage}
                      </Badge>
                    </div>
                    <div className="space-y-2">
                      <label className="text-sm font-medium">Promote to</label>
                      <Select value={effectiveToStage} onValueChange={setToStage}>
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {availableStages.map((st) => (
                            <SelectItem key={st} value={st}>
                              {STAGE_LABELS[st]}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setPromoteOpen(false)}>
                      Cancel
                    </Button>
                    <Button onClick={handlePromote} disabled={promote.isPending}>
                      {promote.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      Promote
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>

              {/* Retire dialog */}
              <Dialog open={retireOpen} onOpenChange={setRetireOpen}>
                <DialogTrigger asChild>
                  <Button variant="outline" size="sm" className="gap-1.5 text-red-600 hover:text-red-700 border-red-200 hover:border-red-300">
                    <XCircle className="h-4 w-4" />
                    Retire
                  </Button>
                </DialogTrigger>
                <DialogContent>
                  <DialogHeader>
                    <DialogTitle>Retire {name}</DialogTitle>
                  </DialogHeader>
                  <div className="space-y-4 py-2">
                    <div className="space-y-2">
                      <label className="text-sm font-medium">Reason for retirement</label>
                      <Input
                        placeholder="e.g. Consistent underperformance, regime shift..."
                        value={retireReason}
                        onChange={(e) => setRetireReason(e.target.value)}
                      />
                    </div>
                  </div>
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setRetireOpen(false)}>
                      Cancel
                    </Button>
                    <Button
                      variant="destructive"
                      onClick={handleRetire}
                      disabled={retire.isPending || !retireReason.trim()}
                    >
                      {retire.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      Retire Strategy
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
            </div>
          )}
        </div>

        {/* Metrics: two-column layout */}
        <div className="grid gap-6 md:grid-cols-2">
          {/* Backtest Metrics */}
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Backtest Metrics</CardTitle>
            </CardHeader>
            <CardContent className="space-y-0">
              <MetricRow label="Sharpe Ratio" value={fmt(s.backtest_sharpe)} />
              <MetricRow label="Profit Factor" value={fmt(s.backtest_pf)} />
              <MetricRow label="Walk-Forward Efficiency" value={fmt(s.backtest_wfe)} />
              <MetricRow label="Sortino Ratio" value={fmt(s.backtest_sortino)} />
              <MetricRow label="MC Prob. Profit" value={pct(s.mc_prob_profit)} />
              <MetricRow label="MC Risk of Ruin" value={pct(s.mc_risk_of_ruin)} />
            </CardContent>
          </Card>

          {/* CPCV Validation */}
          {hasCpcv ? (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">CPCV Validation</CardTitle>
              </CardHeader>
              <CardContent className="space-y-0">
                <div className="flex items-center justify-between py-2 border-b border-slate-100">
                  <span className="text-sm text-slate-600">Deflated Sharpe</span>
                  <span className={`text-sm font-medium tabular-nums ${
                    Number(s.cpcv_deflated_sharpe) > 0 ? 'text-emerald-600' : 'text-red-600'
                  }`}>
                    {fmt3(s.cpcv_deflated_sharpe)}
                  </span>
                </div>
                <div className="flex items-center justify-between py-2 border-b border-slate-100">
                  <span className="text-sm text-slate-600">Prob. of Loss</span>
                  <span className={`text-sm font-medium tabular-nums ${
                    s.cpcv_prob_of_loss != null && Number(s.cpcv_prob_of_loss) < 0.5
                      ? 'text-emerald-600'
                      : 'text-red-600'
                  }`}>
                    {pct(s.cpcv_prob_of_loss)}
                  </span>
                </div>
                <div className="flex items-center justify-between py-2 border-b border-slate-100 last:border-0">
                  <span className="text-sm text-slate-600">Mean Sharpe</span>
                  <span className="text-sm font-medium tabular-nums text-slate-900">
                    {fmt3(s.cpcv_mean_sharpe)}
                  </span>
                </div>
              </CardContent>
            </Card>
          ) : (
            /* Live Metrics - shown in right column when no CPCV */
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Live Metrics</CardTitle>
              </CardHeader>
              <CardContent className="space-y-0">
                <MetricRow
                  label="Sharpe Ratio"
                  value={fmt(s.live_sharpe)}
                  warn={diverges(s.backtest_sharpe, s.live_sharpe)}
                />
                <MetricRow
                  label="Profit Factor"
                  value={fmt(s.live_pf)}
                  warn={diverges(s.backtest_pf, s.live_pf)}
                />
                <MetricRow
                  label="Sortino Ratio"
                  value={fmt(s.live_sortino)}
                  warn={diverges(s.backtest_sortino, s.live_sortino)}
                />
                {(diverges(s.backtest_sharpe, s.live_sharpe) ||
                  diverges(s.backtest_pf, s.live_pf) ||
                  diverges(s.backtest_sortino, s.live_sortino)) && (
                  <div className="mt-3 flex items-start gap-2 rounded-md bg-amber-50 p-3 text-xs text-amber-700">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>
                      One or more live metrics diverge from backtest by more than 30%. Review
                      strategy performance and consider parameter adjustment.
                    </span>
                  </div>
                )}
              </CardContent>
            </Card>
          )}
        </div>

        {/* Live Metrics - shown as separate card when CPCV exists */}
        {hasCpcv && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Live Metrics</CardTitle>
            </CardHeader>
            <CardContent className="space-y-0">
              <MetricRow
                label="Sharpe Ratio"
                value={fmt(s.live_sharpe)}
                warn={diverges(s.backtest_sharpe, s.live_sharpe)}
              />
              <MetricRow
                label="Profit Factor"
                value={fmt(s.live_pf)}
                warn={diverges(s.backtest_pf, s.live_pf)}
              />
              <MetricRow
                label="Sortino Ratio"
                value={fmt(s.live_sortino)}
                warn={diverges(s.backtest_sortino, s.live_sortino)}
              />
              {(diverges(s.backtest_sharpe, s.live_sharpe) ||
                diverges(s.backtest_pf, s.live_pf) ||
                diverges(s.backtest_sortino, s.live_sortino)) && (
                <div className="mt-3 flex items-start gap-2 rounded-md bg-amber-50 p-3 text-xs text-amber-700">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    One or more live metrics diverge from backtest by more than 30%. Review
                    strategy performance and consider parameter adjustment.
                  </span>
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {/* Per-Pair Optimization */}
        {pairBreakdown && pairBreakdown.length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">
                Per-Pair Optimization
                <span className="ml-2 text-sm font-normal text-slate-500">
                  ({pairBreakdown.length} pairs)
                </span>
              </CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Pair</TableHead>
                    <TableHead className="text-right">Fitness</TableHead>
                    <TableHead className="text-right">Sharpe</TableHead>
                    <TableHead className="text-right">PF</TableHead>
                    <TableHead className="text-right">Trades</TableHead>
                    <TableHead className="text-right">PnL</TableHead>
                    <TableHead className="text-right">WFE</TableHead>
                    <TableHead className="text-right">MC RoR</TableHead>
                    <TableHead className="text-right">CPCV dS</TableHead>
                    <TableHead>Session</TableHead>
                    <TableHead>Overlay</TableHead>
                    <TableHead className="text-center">ML</TableHead>
                    <TableHead className="text-center">Overrides</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {pairBreakdown.map((pb) => (
                    <TableRow key={pb.pair}>
                      <TableCell className="font-medium text-sm">{pb.pair}</TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        (pb.fitness ?? 0) >= 0.6 ? 'text-emerald-600' : (pb.fitness ?? 0) >= 0.3 ? 'text-amber-600' : (pb.fitness ?? 0) > 0 ? 'text-red-500' : 'text-slate-400'
                      }`}>
                        {pb.fitness != null ? pb.fitness.toFixed(3) : '-'}
                        {pb.fitness_stage && (
                          <span className="block text-[10px] text-slate-400">{pb.fitness_stage}</span>
                        )}
                      </TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        (pb.sharpe ?? 0) > 0 ? 'text-emerald-600' : (pb.sharpe ?? 0) < 0 ? 'text-red-500' : 'text-slate-400'
                      }`}>
                        {pb.sharpe != null ? pb.sharpe.toFixed(2) : '-'}
                      </TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        (pb.pf ?? 0) > 1 ? 'text-emerald-600' : 'text-slate-400'
                      }`}>
                        {pb.pf != null ? pb.pf.toFixed(2) : '-'}
                      </TableCell>
                      <TableCell className="text-right tabular-nums text-sm text-slate-600">
                        {pb.trades ?? '-'}
                      </TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        (pb.pnl ?? 0) > 0 ? 'text-emerald-600' : (pb.pnl ?? 0) < 0 ? 'text-red-500' : 'text-slate-400'
                      }`}>
                        {pb.pnl != null ? pb.pnl.toFixed(0) : '-'}
                      </TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        (pb.wfe ?? 0) >= 0.5 ? 'text-emerald-600' : (pb.wfe ?? 0) >= 0.3 ? 'text-amber-600' : pb.wfe != null ? 'text-red-500' : 'text-slate-400'
                      }`}>
                        {pb.wfe != null ? pb.wfe.toFixed(2) : '-'}
                      </TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        pb.mc ? (pb.mc.risk_of_ruin >= 0.30 ? 'text-red-500' : pb.mc.risk_of_ruin >= 0.15 ? 'text-amber-600' : 'text-emerald-600') : 'text-slate-400'
                      }`}>
                        {pb.mc ? (pb.mc.risk_of_ruin * 100).toFixed(0) + '%' : '-'}
                      </TableCell>
                      <TableCell className={`text-right tabular-nums text-sm ${
                        pb.cpcv ? (pb.cpcv.deflated_sharpe > 0 ? 'text-emerald-600' : 'text-red-500') : 'text-slate-400'
                      }`}>
                        {pb.cpcv ? pb.cpcv.deflated_sharpe.toFixed(2) : '-'}
                      </TableCell>
                      <TableCell className="text-sm text-slate-600">
                        {pb.session ? (
                          <Badge variant="outline" className="bg-blue-50 text-blue-700 border-blue-200">
                            {pb.session}
                          </Badge>
                        ) : (
                          <span className="text-slate-400">-</span>
                        )}
                      </TableCell>
                      <TableCell className="text-sm text-slate-600">
                        {pb.overlay ? (
                          <Badge variant="outline" className="bg-purple-50 text-purple-700 border-purple-200">
                            {pb.overlay}
                          </Badge>
                        ) : (
                          <span className="text-slate-400">-</span>
                        )}
                      </TableCell>
                      <TableCell className="text-center">
                        {pb.has_ml_model ? (
                          <Check className="inline h-4 w-4 text-emerald-600" />
                        ) : (
                          <Minus className="inline h-4 w-4 text-slate-300" />
                        )}
                      </TableCell>
                      <TableCell className="text-center">
                        <span className={`text-sm font-medium tabular-nums ${
                          pb.param_overrides > 0 ? 'text-amber-600' : 'text-slate-400'
                        }`}>
                          {pb.param_overrides}
                        </span>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        )}

        {/* Overlay Testing Results */}
        {!!s.overlay_results && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">
                Overlay Testing
                {!!s.best_overlay && String(s.best_overlay) !== 'raw' && (
                  <Badge className="ml-2 bg-emerald-600">{String(s.best_overlay)}</Badge>
                )}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-0">
                {Object.entries(s.overlay_results as Record<string, Record<string, number>>).map(
                  ([name, result]) => (
                    <div
                      key={name}
                      className={`flex items-center justify-between py-2 border-b border-slate-100 last:border-0 ${
                        name === String(s.best_overlay) ? 'bg-emerald-50 px-2 -mx-2 rounded' : ''
                      }`}
                    >
                      <span className="text-sm font-medium">
                        {name === 'raw' ? 'Raw (no overlays)' :
                         name === 'regime' ? 'Regime Filter (HMM+GARCH)' :
                         name === 'htf_bias' ? 'Higher TF Bias (H4 EMA50)' :
                         name === 'regime+htf' ? 'Regime + HTF Combined' : name}
                        {name === String(s.best_overlay) && <span className="ml-1 text-emerald-600 text-xs">BEST</span>}
                      </span>
                      <span className="text-xs font-mono text-slate-600 space-x-3">
                        <span>Sharpe: {fmt(result.sharpe)}</span>
                        <span>PF: {fmt(result.pf)}</span>
                        <span>WR: {pct(result.win_rate)}</span>
                        <span>Trades: {result.trades}</span>
                      </span>
                    </div>
                  )
                )}
                {s.meta_labeling_sharpe != null && (
                  <div className="flex items-center justify-between py-2 border-b border-slate-100 last:border-0">
                    <span className="text-sm font-medium">
                      + ML Meta-Labeling (LightGBM)
                    </span>
                    <span className="text-xs font-mono text-slate-600">
                      Sharpe: {fmt(s.meta_labeling_sharpe)}
                    </span>
                  </div>
                )}
              </div>
            </CardContent>
          </Card>
        )}

        {/* Fitness History */}
        {(s.fitness_history as Array<{ cycle: number; score: number; timestamp: string }> | null)?.length ? (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle className="text-base">
                  Fitness History
                  {s.best_ever_fitness != null && (
                    <Badge variant="outline" className="ml-2 bg-emerald-50 text-emerald-700 border-emerald-200 text-xs">
                      Best Ever: {Number(s.best_ever_fitness).toFixed(3)}
                    </Badge>
                  )}
                </CardTitle>
                {s.stagnant_cycles != null && Number(s.stagnant_cycles) > 0 && (
                  <Badge variant="outline" className="bg-amber-50 text-amber-700 border-amber-200 text-xs">
                    <AlertTriangle className="mr-1 inline h-3 w-3" />
                    {Number(s.stagnant_cycles)} stagnant cycles
                  </Badge>
                )}
              </div>
            </CardHeader>
            <CardContent>
              <div className="flex items-end gap-0.5 h-16">
                {(s.fitness_history as Array<{ cycle: number; score: number; timestamp: string }>).slice(-50).map((h, i) => (
                  <div
                    key={i}
                    className={`flex-1 rounded-t ${
                      h.score > 0.6 ? 'bg-green-500' :
                      h.score > 0.3 ? 'bg-yellow-500' : 'bg-red-500'
                    }`}
                    style={{ height: `${Math.max(4, h.score * 100)}%` }}
                    title={`Cycle ${h.cycle}: ${h.score.toFixed(3)}`}
                  />
                ))}
              </div>
              <div className="flex justify-between text-xs text-muted-foreground mt-1">
                <span>Oldest</span>
                <span>Current: {s.fitness_score != null ? Number(s.fitness_score).toFixed(3) : '\u2014'}</span>
              </div>
            </CardContent>
          </Card>
        ) : null}

        {/* Enhancement Log */}
        {(s.enhancements_applied as Array<{ stage: string; cycle: number; fitness_before: number; fitness_after: number; kept: boolean; version: string }> | null)?.length ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Enhancement Log</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-2 max-h-60 overflow-y-auto">
                {(s.enhancements_applied as Array<{ stage: string; cycle: number; fitness_before: number; fitness_after: number; kept: boolean; version: string }>).slice().reverse().map((e, i) => (
                  <div key={i} className="flex items-center gap-2 text-sm">
                    <Badge variant={e.kept ? 'default' : 'secondary'} className="text-xs">
                      {e.stage}
                    </Badge>
                    <span className="text-muted-foreground">v{e.version}</span>
                    <span className={
                      e.fitness_after > e.fitness_before ? 'text-green-600' : 'text-muted-foreground'
                    }>
                      {e.fitness_before.toFixed(3)} &rarr; {e.fitness_after.toFixed(3)}
                    </span>
                    {!e.kept && <span className="text-xs text-red-500">reverted</span>}
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        ) : null}

        {/* Version History */}
        {versions && versions.length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Version History</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-2">
                {versions.map((v, i) => (
                  <div key={i} className="flex items-center gap-3 text-sm">
                    <Badge variant="outline">{v.version}</Badge>
                    <span className="text-muted-foreground">{v.change_description}</span>
                    <span className="text-xs">
                      fitness: {v.fitness_score?.toFixed(3) ?? '\u2014'}
                    </span>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        )}

        {/* Parameters */}
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Parameters</CardTitle>
          </CardHeader>
          <CardContent>
            {Object.keys(parameters).length > 0 ? (
              <div>
                <h4 className="mb-3 text-sm font-medium text-slate-700">Global Parameters</h4>
                <div className="rounded-md border border-slate-200">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-1/3">Parameter</TableHead>
                        <TableHead>Value</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {Object.entries(parameters).map(([key, val]) => (
                        <TableRow key={key}>
                          <TableCell className="font-mono text-xs text-slate-700">{key}</TableCell>
                          <TableCell className="font-mono text-xs text-slate-600">
                            {typeof val === 'object' && val !== null
                              ? JSON.stringify(val)
                              : String(val ?? '-')}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            ) : (
              <p className="text-sm text-slate-500">No parameters configured.</p>
            )}

            {Object.keys(pairParameters).length > 0 && (
              <div className="mt-4">
                <h4 className="mb-2 text-sm font-medium text-slate-700">Pair Parameters</h4>
                <pre className="rounded-md bg-slate-50 p-4 text-xs text-slate-700 overflow-x-auto">
                  {JSON.stringify(pairParameters, null, 2)}
                </pre>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Pairs */}
        <Card>
          <CardHeader>
            <CardTitle className="text-base">
              Assigned Pairs
              <span className="ml-2 text-sm font-normal text-slate-500">({pairs.length})</span>
            </CardTitle>
          </CardHeader>
          <CardContent>
            {pairs.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {pairs.map((pair) => (
                  <Badge key={pair} variant="secondary">
                    {pair}
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="text-sm text-slate-500">No pairs assigned.</p>
            )}
          </CardContent>
        </Card>

        {/* Trade History */}
        {trades.length > 0 && (
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle className="text-base">
                  Trade History
                  <span className="ml-2 text-sm font-normal text-slate-500">
                    ({trades.length} total)
                  </span>
                </CardTitle>
                {totalPages > 1 && (
                  <div className="flex items-center gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 w-7 p-0"
                      disabled={tradePage === 0}
                      onClick={() => setTradePage((p) => p - 1)}
                    >
                      <ChevronLeft className="h-4 w-4" />
                    </Button>
                    <span className="text-xs text-slate-500 tabular-nums">
                      {tradePage + 1} / {totalPages}
                    </span>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 w-7 p-0"
                      disabled={tradePage >= totalPages - 1}
                      onClick={() => setTradePage((p) => p + 1)}
                    >
                      <ChevronRight className="h-4 w-4" />
                    </Button>
                  </div>
                )}
              </div>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Time</TableHead>
                    <TableHead>Pair</TableHead>
                    <TableHead>Direction</TableHead>
                    <TableHead className="text-right">Entry</TableHead>
                    <TableHead className="text-right">Exit</TableHead>
                    <TableHead className="text-right">Units</TableHead>
                    <TableHead className="text-right">PnL</TableHead>
                    <TableHead>Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {pagedTrades.map((t, i) => {
                    const pnl = Number(t.pnl)
                    return (
                      <TableRow key={String(t.id ?? i)}>
                        <TableCell className="text-xs text-slate-500">
                          {t.timestamp
                            ? new Date(String(t.timestamp)).toLocaleDateString()
                            : '-'}
                        </TableCell>
                        <TableCell className="font-medium text-sm">
                          {String(t.pair ?? '-')}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className={
                              String(t.direction) === 'long'
                                ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                                : 'bg-red-50 text-red-700 border-red-200'
                            }
                          >
                            {String(t.direction ?? '-')}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right tabular-nums text-sm">
                          {t.entry_price != null ? Number(t.entry_price).toFixed(5) : '-'}
                        </TableCell>
                        <TableCell className="text-right tabular-nums text-sm">
                          {t.exit_price != null ? Number(t.exit_price).toFixed(5) : '-'}
                        </TableCell>
                        <TableCell className="text-right tabular-nums text-sm">
                          {t.units != null ? Number(t.units).toLocaleString() : '-'}
                        </TableCell>
                        <TableCell
                          className={`text-right tabular-nums text-sm font-medium ${
                            pnl > 0
                              ? 'text-emerald-600'
                              : pnl < 0
                              ? 'text-red-600'
                              : ''
                          }`}
                        >
                          {t.pnl != null ? pnl.toFixed(2) : '-'}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className={
                              String(t.status) === 'closed'
                                ? 'bg-slate-100 text-slate-600 border-slate-200'
                                : 'bg-blue-50 text-blue-700 border-blue-200'
                            }
                          >
                            {String(t.status ?? '-')}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        )}
      </div>
    </>
  )
}
