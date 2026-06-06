import { lazy, Suspense } from 'react'
import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Toaster } from 'sonner'
import { Sidebar } from '@/components/layout/Sidebar'
import { useWebSocket } from '@/hooks/useWebSocket'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 2,
      refetchOnWindowFocus: false,
    },
  },
})

const Dashboard = lazy(() => import('@/pages/Dashboard'))
const Strategies = lazy(() => import('@/pages/Strategies'))
const StrategyDetail = lazy(() => import('@/pages/StrategyDetail'))
const Trades = lazy(() => import('@/pages/Trades'))
const Research = lazy(() => import('@/pages/Research'))
const Risk = lazy(() => import('@/pages/Risk'))
const Performance = lazy(() => import('@/pages/Performance'))
const Services = lazy(() => import('@/pages/Services'))
const Logs = lazy(() => import('@/pages/Logs'))
const Approvals = lazy(() => import('@/pages/Approvals'))
const Settings = lazy(() => import('@/pages/Settings'))

function Loading() {
  return (
    <div className="flex h-full items-center justify-center">
      <div className="text-sm text-slate-500">Loading...</div>
    </div>
  )
}

function AppShell() {
  useWebSocket()

  return (
    <div className="flex min-h-screen bg-slate-50">
      <Sidebar />
      <main className="ml-60 flex-1">
        <Suspense fallback={<Loading />}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/strategies" element={<Strategies />} />
            <Route path="/strategies/:id" element={<StrategyDetail />} />
            <Route path="/trades" element={<Trades />} />
            <Route path="/research" element={<Research />} />
            <Route path="/risk" element={<Risk />} />
            <Route path="/performance" element={<Performance />} />
            <Route path="/services" element={<Services />} />
            <Route path="/logs" element={<Logs />} />
            <Route path="/approvals" element={<Approvals />} />
            <Route path="/settings" element={<Settings />} />
          </Routes>
        </Suspense>
      </main>
      <Toaster position="bottom-right" richColors />
    </div>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppShell />
      </BrowserRouter>
    </QueryClientProvider>
  )
}
