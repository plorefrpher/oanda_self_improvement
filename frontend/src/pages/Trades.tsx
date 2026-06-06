import { useState, useMemo } from 'react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useTrades } from '@/api/hooks'

export default function Trades() {
  const [pair, setPair] = useState('')
  const [strategyId, setStrategyId] = useState('')
  const [status, setStatus] = useState('all')
  const [direction, setDirection] = useState('all')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [appliedFilters, setAppliedFilters] = useState<Record<string, string>>({})

  const { data, isLoading } = useTrades(
    Object.keys(appliedFilters).length > 0 ? appliedFilters : undefined
  )

  const trades = data?.trades ?? []
  const totalCount = data?.count ?? 0

  const stats = useMemo(() => {
    const wins = trades.filter((t) => (t.pnl ?? 0) > 0).length
    const losses = trades.filter((t) => (t.pnl ?? 0) < 0).length
    const totalPnl = trades.reduce((sum, t) => sum + (t.pnl ?? 0), 0)
    const winRate = trades.length > 0 ? (wins / trades.length) * 100 : 0
    return { wins, losses, totalPnl, winRate }
  }, [trades])

  function applyFilters() {
    const params: Record<string, string> = {}
    if (pair) params.pair = pair
    if (strategyId) params.strategy_id = strategyId
    if (status !== 'all') params.status = status
    if (direction !== 'all') params.direction = direction
    if (startDate) params.start_date = startDate
    if (endDate) params.end_date = endDate
    setAppliedFilters(params)
  }

  function clearFilters() {
    setPair('')
    setStrategyId('')
    setStatus('all')
    setDirection('all')
    setStartDate('')
    setEndDate('')
    setAppliedFilters({})
  }

  return (
    <>
      <Header title="Trades" />
      <div className="space-y-6 p-6">
        {/* Summary Stats */}
        <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-medium text-slate-500">Total Trades</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-2xl font-bold">{totalCount}</p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-medium text-slate-500">Wins</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-2xl font-bold text-emerald-600">{stats.wins}</p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-medium text-slate-500">Losses</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-2xl font-bold text-red-600">{stats.losses}</p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-medium text-slate-500">Win Rate</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-2xl font-bold">{stats.winRate.toFixed(2)}%</p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-medium text-slate-500">Total P&L</CardTitle>
            </CardHeader>
            <CardContent>
              <p
                className={`text-2xl font-bold ${
                  stats.totalPnl >= 0 ? 'text-emerald-600' : 'text-red-600'
                }`}
              >
                {stats.totalPnl >= 0 ? '+' : ''}
                {stats.totalPnl.toFixed(2)}
              </p>
            </CardContent>
          </Card>
        </div>

        {/* Filter Bar */}
        <Card>
          <CardContent className="pt-6">
            <div className="flex flex-wrap items-end gap-3">
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Pair</label>
                <Input
                  placeholder="e.g. EUR_USD"
                  value={pair}
                  onChange={(e) => setPair(e.target.value)}
                  className="w-36"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Strategy ID</label>
                <Input
                  placeholder="e.g. 1"
                  value={strategyId}
                  onChange={(e) => setStrategyId(e.target.value)}
                  className="w-28"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Status</label>
                <Select value={status} onValueChange={setStatus}>
                  <SelectTrigger className="w-28">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All</SelectItem>
                    <SelectItem value="open">Open</SelectItem>
                    <SelectItem value="closed">Closed</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Direction</label>
                <Select value={direction} onValueChange={setDirection}>
                  <SelectTrigger className="w-28">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All</SelectItem>
                    <SelectItem value="long">Long</SelectItem>
                    <SelectItem value="short">Short</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">Start Date</label>
                <Input
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  className="w-40"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-500">End Date</label>
                <Input
                  type="date"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  className="w-40"
                />
              </div>
              <Button onClick={applyFilters}>Filter</Button>
              <Button variant="outline" onClick={clearFilters}>
                Clear
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Trade Table */}
        <Card>
          <CardContent className="p-0">
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">Loading trades...</p>
              </div>
            ) : trades.length === 0 ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">No trades found</p>
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Timestamp</TableHead>
                    <TableHead>Pair</TableHead>
                    <TableHead>Direction</TableHead>
                    <TableHead className="text-right">Entry</TableHead>
                    <TableHead className="text-right">Exit</TableHead>
                    <TableHead className="text-right">SL</TableHead>
                    <TableHead className="text-right">TP</TableHead>
                    <TableHead className="text-right">Units</TableHead>
                    <TableHead className="text-right">P&L</TableHead>
                    <TableHead>Strategy</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Regime</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {trades.map((trade) => (
                    <TableRow key={trade.id}>
                      <TableCell className="text-xs text-slate-600">
                        {new Date(trade.timestamp).toLocaleString()}
                      </TableCell>
                      <TableCell className="font-medium">{trade.pair}</TableCell>
                      <TableCell>
                        <Badge
                          variant={trade.direction === 'long' ? 'default' : 'secondary'}
                          className={
                            trade.direction === 'long'
                              ? 'bg-emerald-600 hover:bg-emerald-700'
                              : 'bg-red-600 text-white hover:bg-red-700'
                          }
                        >
                          {trade.direction.toUpperCase()}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right font-mono text-sm">
                        {trade.entry_price.toFixed(5)}
                      </TableCell>
                      <TableCell className="text-right font-mono text-sm">
                        {trade.exit_price != null ? trade.exit_price.toFixed(5) : '-'}
                      </TableCell>
                      <TableCell className="text-right font-mono text-sm">
                        {trade.stop_loss != null ? trade.stop_loss.toFixed(5) : '-'}
                      </TableCell>
                      <TableCell className="text-right font-mono text-sm">
                        {trade.take_profit != null ? trade.take_profit.toFixed(5) : '-'}
                      </TableCell>
                      <TableCell className="text-right font-mono text-sm">
                        {trade.units.toLocaleString()}
                      </TableCell>
                      <TableCell
                        className={`text-right font-mono text-sm font-semibold ${
                          trade.pnl != null
                            ? trade.pnl >= 0
                              ? 'text-emerald-600'
                              : 'text-red-600'
                            : 'text-slate-400'
                        }`}
                      >
                        {trade.pnl != null
                          ? `${trade.pnl >= 0 ? '+' : ''}${trade.pnl.toFixed(2)}`
                          : '-'}
                      </TableCell>
                      <TableCell className="text-sm">{trade.strategy_name ?? '-'}</TableCell>
                      <TableCell>
                        <Badge variant={trade.status === 'open' ? 'outline' : 'secondary'}>
                          {trade.status}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-sm text-slate-600">
                        {trade.regime ?? '-'}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  )
}
