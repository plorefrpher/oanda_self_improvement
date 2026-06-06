import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowUpCircle, XCircle, Eye, Loader2 } from 'lucide-react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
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
import { useStrategies, usePromoteStrategy, useRetireStrategy } from '@/api/hooks'
import type { Strategy } from '@/types'

const STAGES = [
  'all',
  'research',
  'build',
  'backtest',
  'optimise',
  'demo_testing',
  'live_ready',
  'retired',
] as const

const STAGE_ORDER = [
  'research',
  'build',
  'backtest',
  'optimise',
  'demo_testing',
  'live_ready',
] as const

const STAGE_LABELS: Record<string, string> = {
  all: 'All',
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

function fmt(v: number | null | undefined): string {
  if (v == null) return '-'
  return v.toFixed(2)
}

function PromoteDialog({ strategy }: { strategy: Strategy }) {
  const [open, setOpen] = useState(false)
  const [toStage, setToStage] = useState(nextStage(strategy.lifecycle_stage))
  const promote = usePromoteStrategy()

  const currentIdx = STAGE_ORDER.indexOf(
    strategy.lifecycle_stage as typeof STAGE_ORDER[number]
  )
  const availableStages = STAGE_ORDER.slice(currentIdx + 1)

  function handlePromote() {
    promote.mutate(
      { id: strategy.id, toStage },
      { onSuccess: () => setOpen(false) }
    )
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="ghost" size="sm" className="h-7 gap-1 text-xs">
          <ArrowUpCircle className="h-3.5 w-3.5" />
          Promote
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Promote {strategy.name}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 py-2">
          <div className="space-y-2">
            <label className="text-sm font-medium">Current stage</label>
            <Badge variant="outline" className={stageBadgeClass(strategy.lifecycle_stage)}>
              {STAGE_LABELS[strategy.lifecycle_stage] ?? strategy.lifecycle_stage}
            </Badge>
          </div>
          <div className="space-y-2">
            <label className="text-sm font-medium">Promote to</label>
            <Select value={toStage} onValueChange={setToStage}>
              <SelectTrigger className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {availableStages.map((s) => (
                  <SelectItem key={s} value={s}>
                    {STAGE_LABELS[s]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button onClick={handlePromote} disabled={promote.isPending}>
            {promote.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Promote
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function RetireDialog({ strategy }: { strategy: Strategy }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const retire = useRetireStrategy()

  function handleRetire() {
    retire.mutate(
      { id: strategy.id, reason },
      {
        onSuccess: () => {
          setOpen(false)
          setReason('')
        },
      }
    )
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="ghost" size="sm" className="h-7 gap-1 text-xs text-red-600 hover:text-red-700">
          <XCircle className="h-3.5 w-3.5" />
          Retire
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Retire {strategy.name}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 py-2">
          <div className="space-y-2">
            <label className="text-sm font-medium">Reason for retirement</label>
            <Input
              placeholder="e.g. Consistent underperformance, regime shift..."
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={handleRetire}
            disabled={retire.isPending || !reason.trim()}
          >
            {retire.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Retire Strategy
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function PairsCell({ strategy }: { strategy: Strategy }) {
  const pairCount = strategy.pairs?.length ?? 0
  const pm = strategy.pair_metrics
  if (!pm || Object.keys(pm).length === 0) {
    return <span className="tabular-nums text-muted-foreground">{pairCount} pairs</span>
  }

  const entries = Object.entries(pm)
  const profitable = entries.filter(([, m]) => m.pnl > 0).length
  const best = entries.reduce((a, b) => (b[1].sharpe > a[1].sharpe ? b : a))
  const bestPair = best[0].replace('_', '/')
  const bestSharpe = best[1].sharpe

  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs font-medium" title={`Best pair: ${bestPair} (Sharpe ${bestSharpe})`}>
        {bestPair}{' '}
        <span className={bestSharpe > 0 ? 'text-emerald-600' : 'text-red-500'}>
          {bestSharpe.toFixed(2)}
        </span>
      </span>
      <span className="text-[10px] text-muted-foreground">
        <span className={profitable > 0 ? 'text-emerald-600' : 'text-red-500'}>{profitable}</span>
        /{pairCount} profitable
      </span>
    </div>
  )
}

function McProbCell({ value }: { value: number | null }) {
  if (value == null) return <span className="text-muted-foreground">-</span>

  const pct = Math.round(value * 100)
  const colorClass =
    pct > 60 ? 'text-green-600' :
    pct > 40 ? 'text-yellow-600' :
    'text-red-500'

  return <span className={`tabular-nums font-medium ${colorClass}`}>{pct}%</span>
}

function CpcvCell({ value }: { value: number | null }) {
  if (value == null) return <span className="text-muted-foreground">-</span>

  const colorClass = value > 0 ? 'text-green-600' : 'text-red-500'

  return <span className={`tabular-nums font-medium ${colorClass}`}>{value.toFixed(2)}</span>
}

function StagnantCell({ value }: { value: number | null }) {
  const cycles = value ?? 0

  const colorClass =
    cycles >= 5 ? 'text-red-500 font-semibold' :
    cycles >= 3 ? 'text-amber-600 font-medium' :
    'text-muted-foreground'

  return <span className={`tabular-nums ${colorClass}`}>{cycles}</span>
}

function FitnessCell({ fitness, bestEver }: { fitness: number | null; bestEver: number | null }) {
  const fitnessColor =
    (fitness ?? 0) > 0.6 ? 'text-green-600' :
    (fitness ?? 0) > 0.3 ? 'text-yellow-600' :
    'text-red-500'

  return (
    <div className="leading-tight">
      <span className={fitnessColor}>
        {fitness?.toFixed(3) ?? '\u2014'}
      </span>
      {bestEver != null && (
        <div className="text-[11px] text-muted-foreground">
          best: {bestEver.toFixed(3)}
        </div>
      )}
    </div>
  )
}

function StrategyTable({ strategies }: { strategies: Strategy[] }) {
  if (strategies.length === 0) {
    return (
      <div className="py-12 text-center text-sm text-slate-500">
        No strategies found for this filter.
      </div>
    )
  }

  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Name</TableHead>
            <TableHead>Family</TableHead>
            <TableHead>Stage</TableHead>
            <TableHead className="text-right">BT Sharpe</TableHead>
            <TableHead className="text-right">BT PF</TableHead>
            <TableHead className="text-right">WFE</TableHead>
            <TableHead className="text-right">Live Sharpe</TableHead>
            <TableHead className="text-right">Live PF</TableHead>
            <TableHead>Best Pair</TableHead>
            <TableHead className="text-right">MC Prob</TableHead>
            <TableHead className="text-right">CPCV</TableHead>
            <TableHead className="text-right">Stagnant</TableHead>
            <TableHead>Fitness</TableHead>
            <TableHead>Enh. Stage</TableHead>
            <TableHead>Version</TableHead>
            <TableHead className="text-right">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {strategies.map((s) => {
            const isRetired = s.lifecycle_stage === 'retired'
            return (
              <TableRow key={s.id} className={isRetired ? 'opacity-60' : ''}>
                <TableCell className="font-medium">{s.name}</TableCell>
                <TableCell>
                  <Badge variant="outline" className={familyBadgeClass(s.family)}>
                    {s.family.replace(/_/g, ' ')}
                  </Badge>
                </TableCell>
                <TableCell>
                  <Badge variant="outline" className={stageBadgeClass(s.lifecycle_stage)}>
                    {STAGE_LABELS[s.lifecycle_stage] ?? s.lifecycle_stage}
                  </Badge>
                </TableCell>
                <TableCell className="text-right tabular-nums">{fmt(s.backtest_sharpe)}</TableCell>
                <TableCell className="text-right tabular-nums">{fmt(s.backtest_pf)}</TableCell>
                <TableCell className="text-right tabular-nums">{fmt(s.backtest_wfe)}</TableCell>
                <TableCell className="text-right tabular-nums">{fmt(s.live_sharpe)}</TableCell>
                <TableCell className="text-right tabular-nums">{fmt(s.live_pf)}</TableCell>
                <TableCell>
                  <PairsCell strategy={s} />
                </TableCell>
                <TableCell className="text-right">
                  <McProbCell value={s.mc_prob_profit} />
                </TableCell>
                <TableCell className="text-right">
                  <CpcvCell value={s.cpcv_deflated_sharpe} />
                </TableCell>
                <TableCell className="text-right">
                  <StagnantCell value={s.stagnant_cycles} />
                </TableCell>
                <TableCell>
                  <FitnessCell fitness={s.fitness_score} bestEver={s.best_ever_fitness} />
                </TableCell>
                <TableCell>
                  <Badge variant="outline" className="text-xs">
                    {s.enhancement_stage ?? 'unknown'}
                  </Badge>
                </TableCell>
                <TableCell className="text-xs text-muted-foreground">
                  {s.version ?? '\u2014'}
                </TableCell>
                <TableCell className="text-right">
                  <div className="flex items-center justify-end gap-1">
                    <Link to={`/strategies/${s.id}`}>
                      <Button variant="ghost" size="sm" className="h-7 gap-1 text-xs">
                        <Eye className="h-3.5 w-3.5" />
                        View
                      </Button>
                    </Link>
                    {!isRetired && <PromoteDialog strategy={s} />}
                    {!isRetired && <RetireDialog strategy={s} />}
                  </div>
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
    </div>
  )
}

export default function Strategies() {
  const { data: strategies, isLoading, error } = useStrategies()

  function filterByStage(stage: string): Strategy[] {
    if (!strategies) return []
    if (stage === 'all') return strategies
    return strategies.filter((s) => s.lifecycle_stage === stage)
  }

  return (
    <>
      <Header title="Strategies" />
      <div className="p-6 space-y-6">
        {isLoading && (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-8 w-8 animate-spin text-slate-400" />
          </div>
        )}

        {error && (
          <Card>
            <CardContent className="py-8 text-center text-sm text-red-500">
              Failed to load strategies: {(error as Error).message}
            </CardContent>
          </Card>
        )}

        {strategies && (
          <Tabs defaultValue="all">
            <TabsList>
              {STAGES.map((stage) => {
                const count = filterByStage(stage).length
                return (
                  <TabsTrigger key={stage} value={stage}>
                    {STAGE_LABELS[stage]}
                    {count > 0 && (
                      <span className="ml-1.5 rounded-full bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-slate-600">
                        {count}
                      </span>
                    )}
                  </TabsTrigger>
                )
              })}
            </TabsList>

            {STAGES.map((stage) => (
              <TabsContent key={stage} value={stage}>
                <Card>
                  <CardContent className="p-0">
                    <StrategyTable strategies={filterByStage(stage)} />
                  </CardContent>
                </Card>
              </TabsContent>
            ))}
          </Tabs>
        )}
      </div>
    </>
  )
}
