import { useMemo } from 'react'
import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { usePerformanceSummary, usePerformanceDaily } from '@/api/hooks'
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from 'recharts'

export default function Performance() {
  const { data: summary, isLoading: summaryLoading } = usePerformanceSummary()
  const { data: daily, isLoading: dailyLoading } = usePerformanceDaily()

  const equityData = useMemo(() => {
    if (!daily || daily.length === 0) return []
    let cumulative = 0
    return daily.map((d) => {
      cumulative += d.net_pnl
      return { date: d.date, cumulative_pnl: cumulative }
    })
  }, [daily])

  return (
    <>
      <Header title="Performance" />
      <div className="space-y-6 p-6">
        {/* Summary Cards */}
        {summaryLoading ? (
          <div className="flex items-center justify-center py-8">
            <p className="text-sm text-slate-500">Loading summary...</p>
          </div>
        ) : summary ? (
          <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-medium text-slate-500">
                  Total P&L
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p
                  className={`text-2xl font-bold ${
                    (summary.gross_pnl ?? 0) >= 0 ? 'text-emerald-600' : 'text-red-600'
                  }`}
                >
                  {(summary.gross_pnl ?? 0) >= 0 ? '+' : ''}
                  {(summary.gross_pnl ?? 0).toFixed(2)}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-medium text-slate-500">
                  Win Rate
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-2xl font-bold">
                  {summary.win_rate != null ? `${summary.win_rate.toFixed(2)}%` : '-'}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-medium text-slate-500">
                  Profit Factor
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-2xl font-bold">
                  {summary.profit_factor != null
                    ? summary.profit_factor.toFixed(4)
                    : '-'}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-medium text-slate-500">
                  Max Drawdown
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-2xl font-bold text-red-600">
                  {summary.max_drawdown != null
                    ? `${summary.max_drawdown.toFixed(2)}%`
                    : '-'}
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-medium text-slate-500">
                  Total Trades
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-2xl font-bold">{summary.total_trades}</p>
              </CardContent>
            </Card>
          </div>
        ) : null}

        {/* Equity Curve Chart */}
        <Card>
          <CardHeader>
            <CardTitle>Equity Curve</CardTitle>
          </CardHeader>
          <CardContent>
            {dailyLoading ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">Loading chart...</p>
              </div>
            ) : equityData.length === 0 ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">No performance data available</p>
              </div>
            ) : (
              <ResponsiveContainer width="100%" height={350}>
                <LineChart
                  data={equityData}
                  margin={{ top: 5, right: 30, left: 20, bottom: 5 }}
                >
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis
                    dataKey="date"
                    tick={{ fontSize: 12 }}
                    tickFormatter={(v: string) => {
                      const d = new Date(v)
                      return `${d.getMonth() + 1}/${d.getDate()}`
                    }}
                  />
                  <YAxis
                    tick={{ fontSize: 12 }}
                    tickFormatter={(v: number) => v.toFixed(0)}
                  />
                  <Tooltip
                    formatter={(value: unknown) => [`${Number(value).toFixed(2)}`, 'Cumulative P&L']}
                    labelFormatter={(label: unknown) => `Date: ${String(label)}`}
                  />
                  <Line
                    type="monotone"
                    dataKey="cumulative_pnl"
                    stroke="#3b82f6"
                    strokeWidth={2}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        {/* Daily Performance Table */}
        <Card>
          <CardHeader>
            <CardTitle>Daily Performance</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            {dailyLoading ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">Loading daily data...</p>
              </div>
            ) : !daily || daily.length === 0 ? (
              <div className="flex items-center justify-center py-12">
                <p className="text-sm text-slate-500">No daily records</p>
              </div>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Date</TableHead>
                    <TableHead className="text-right">Trades</TableHead>
                    <TableHead className="text-right">Wins</TableHead>
                    <TableHead className="text-right">Losses</TableHead>
                    <TableHead className="text-right">Win Rate</TableHead>
                    <TableHead className="text-right">Gross P&L</TableHead>
                    <TableHead className="text-right">Net P&L</TableHead>
                    <TableHead className="text-right">Profit Factor</TableHead>
                    <TableHead className="text-right">Max DD</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {daily.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell className="font-medium">{row.date}</TableCell>
                      <TableCell className="text-right">{row.trades_count}</TableCell>
                      <TableCell className="text-right text-emerald-600">
                        {row.wins}
                      </TableCell>
                      <TableCell className="text-right text-red-600">
                        {row.losses}
                      </TableCell>
                      <TableCell className="text-right">
                        {row.win_rate != null ? `${row.win_rate.toFixed(2)}%` : '-'}
                      </TableCell>
                      <TableCell
                        className={`text-right font-mono ${
                          (row.gross_pnl ?? 0) >= 0 ? 'text-emerald-600' : 'text-red-600'
                        }`}
                      >
                        {(row.gross_pnl ?? 0) >= 0 ? '+' : ''}
                        {(row.gross_pnl ?? 0).toFixed(2)}
                      </TableCell>
                      <TableCell
                        className={`text-right font-mono font-semibold ${
                          (row.net_pnl ?? 0) >= 0 ? 'text-emerald-600' : 'text-red-600'
                        }`}
                      >
                        {(row.net_pnl ?? 0) >= 0 ? '+' : ''}
                        {(row.net_pnl ?? 0).toFixed(2)}
                      </TableCell>
                      <TableCell className="text-right">
                        {row.profit_factor != null
                          ? row.profit_factor.toFixed(4)
                          : '-'}
                      </TableCell>
                      <TableCell className="text-right">
                        {row.max_drawdown != null
                          ? `${row.max_drawdown.toFixed(2)}%`
                          : '-'}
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
