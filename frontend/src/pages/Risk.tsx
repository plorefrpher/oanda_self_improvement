import { Header } from '@/components/layout/Header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Progress } from '@/components/ui/progress'
import { useRiskMetrics, useConfig } from '@/api/hooks'
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  ReferenceLine,
} from 'recharts'

function DrawdownGauge({ value }: { value: number }) {
  const color =
    value >= 15 ? 'text-red-600' : value >= 10 ? 'text-amber-500' : 'text-emerald-600'
  const progressColor =
    value >= 15
      ? '[&>div]:bg-red-600'
      : value >= 10
        ? '[&>div]:bg-amber-500'
        : '[&>div]:bg-emerald-600'
  const label = value >= 15 ? 'CRITICAL' : value >= 10 ? 'WARNING' : 'HEALTHY'

  return (
    <div className="flex flex-col items-center gap-3">
      <div className={`text-5xl font-bold ${color}`}>{value.toFixed(2)}%</div>
      <Badge
        variant={value >= 15 ? 'destructive' : value >= 10 ? 'default' : 'secondary'}
        className={
          value >= 10 && value < 15 ? 'bg-amber-500 hover:bg-amber-600' : ''
        }
      >
        {label}
      </Badge>
      <div className="w-full max-w-xs">
        <Progress value={Math.min(value, 20) * 5} className={`h-3 ${progressColor}`} />
      </div>
      <div className="flex w-full max-w-xs justify-between text-xs text-slate-400">
        <span>0%</span>
        <span className="text-amber-500">10%</span>
        <span className="text-red-500">15%</span>
        <span>20%</span>
      </div>
    </div>
  )
}

export default function Risk() {
  const { data: risk, isLoading } = useRiskMetrics()
  const { data: config } = useConfig()

  const riskConfig = (config as Record<string, unknown>)?.risk as
    | Record<string, unknown>
    | undefined

  const exposureData = (risk?.pair_exposures ?? []).map((pe) => ({
    instrument: pe.instrument,
    exposure: pe.exposure,
  }))

  return (
    <>
      <Header title="Risk" />
      <div className="space-y-6 p-6">
        {isLoading ? (
          <div className="flex items-center justify-center py-12">
            <p className="text-sm text-slate-500">Loading risk metrics...</p>
          </div>
        ) : !risk ? (
          <div className="flex items-center justify-center py-12">
            <p className="text-sm text-slate-500">No risk data available</p>
          </div>
        ) : (
          <>
            {/* Trading Status */}
            <div className="flex items-center gap-3">
              <span className="text-sm font-medium text-slate-600">Trading Status:</span>
              <Badge
                variant={risk.is_paused ? 'destructive' : 'default'}
                className={!risk.is_paused ? 'bg-emerald-600 hover:bg-emerald-700' : ''}
              >
                {risk.is_paused ? 'PAUSED' : 'ACTIVE'}
              </Badge>
            </div>

            {/* Gauges Row */}
            <div className="grid gap-6 md:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle>Drawdown</CardTitle>
                </CardHeader>
                <CardContent className="flex justify-center">
                  <DrawdownGauge value={risk.drawdown_pct} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Margin Utilization</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="text-center text-4xl font-bold text-slate-800">
                    {risk.margin_utilization_pct.toFixed(2)}%
                  </div>
                  <Progress
                    value={Math.min(risk.margin_utilization_pct, 100)}
                    className="h-3"
                  />
                  <div className="grid grid-cols-2 gap-4 text-sm">
                    <div>
                      <span className="text-slate-500">Margin Used</span>
                      <p className="font-semibold">{risk.margin_used.toFixed(2)}</p>
                    </div>
                    <div>
                      <span className="text-slate-500">Margin Available</span>
                      <p className="font-semibold">{risk.margin_available.toFixed(2)}</p>
                    </div>
                  </div>
                </CardContent>
              </Card>
            </div>

            {/* Account Overview */}
            <div className="grid gap-4 md:grid-cols-4">
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm font-medium text-slate-500">Balance</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-xl font-bold">{risk.balance.toFixed(2)}</p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm font-medium text-slate-500">NAV</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-xl font-bold">{risk.nav.toFixed(2)}</p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm font-medium text-slate-500">
                    Unrealised P&L
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <p
                    className={`text-xl font-bold ${
                      risk.total_unrealised_pnl >= 0
                        ? 'text-emerald-600'
                        : 'text-red-600'
                    }`}
                  >
                    {risk.total_unrealised_pnl >= 0 ? '+' : ''}
                    {risk.total_unrealised_pnl.toFixed(2)}
                  </p>
                </CardContent>
              </Card>
              <Card>
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm font-medium text-slate-500">
                    Open Trades
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-xl font-bold">{risk.open_trade_count}</p>
                </CardContent>
              </Card>
            </div>

            {/* Pair Exposure Chart */}
            <Card>
              <CardHeader>
                <CardTitle>Pair Exposure</CardTitle>
              </CardHeader>
              <CardContent>
                {exposureData.length === 0 ? (
                  <div className="flex items-center justify-center py-8">
                    <p className="text-sm text-slate-500">No open exposures</p>
                  </div>
                ) : (
                  <ResponsiveContainer width="100%" height={Math.max(exposureData.length * 40, 200)}>
                    <BarChart
                      data={exposureData}
                      layout="vertical"
                      margin={{ top: 5, right: 30, left: 80, bottom: 5 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" />
                      <XAxis
                        type="number"
                        domain={[0, 100]}
                        tickFormatter={(v: number) => `${v}%`}
                      />
                      <YAxis type="category" dataKey="instrument" width={75} />
                      <Tooltip formatter={(value: unknown) => `${Number(value).toFixed(2)}%`} />
                      <ReferenceLine
                        x={50}
                        stroke="#ef4444"
                        strokeDasharray="3 3"
                        label={{ value: '50% limit', position: 'top', fill: '#ef4444' }}
                      />
                      <Bar dataKey="exposure" fill="#3b82f6" radius={[0, 4, 4, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </CardContent>
            </Card>

            {/* Risk Parameters */}
            {riskConfig && (
              <Card>
                <CardHeader>
                  <CardTitle>Risk Parameters</CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="grid gap-4 sm:grid-cols-2 md:grid-cols-4">
                    <div className="rounded-lg border p-4">
                      <p className="text-xs font-medium text-slate-500">
                        Max Risk Per Trade
                      </p>
                      <p className="mt-1 text-lg font-bold">
                        {riskConfig.max_risk_per_trade != null
                          ? `${Number(riskConfig.max_risk_per_trade)}%`
                          : '-'}
                      </p>
                    </div>
                    <div className="rounded-lg border p-4">
                      <p className="text-xs font-medium text-slate-500">Max Total Risk</p>
                      <p className="mt-1 text-lg font-bold">
                        {riskConfig.max_total_risk != null
                          ? `${Number(riskConfig.max_total_risk)}%`
                          : '-'}
                      </p>
                    </div>
                    <div className="rounded-lg border p-4">
                      <p className="text-xs font-medium text-slate-500">Max Drawdown</p>
                      <p className="mt-1 text-lg font-bold">
                        {riskConfig.max_drawdown != null
                          ? `${Number(riskConfig.max_drawdown)}%`
                          : '-'}
                      </p>
                    </div>
                    <div className="rounded-lg border p-4">
                      <p className="text-xs font-medium text-slate-500">
                        Max Pair Exposure
                      </p>
                      <p className="mt-1 text-lg font-bold">
                        {riskConfig.max_pair_exposure != null
                          ? `${Number(riskConfig.max_pair_exposure)}%`
                          : '-'}
                      </p>
                    </div>
                  </div>
                </CardContent>
              </Card>
            )}
          </>
        )}
      </div>
    </>
  )
}
