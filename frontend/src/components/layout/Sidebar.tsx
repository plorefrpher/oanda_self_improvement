import { NavLink } from 'react-router-dom'
import {
  LayoutDashboard,
  Brain,
  ArrowLeftRight,
  FlaskConical,
  Shield,
  TrendingUp,
  Server,
  FileText,
  CheckCircle,
  Settings,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'

interface NavItem {
  to: string
  label: string
  icon: LucideIcon
}

const navItems: NavItem[] = [
  { to: '/', label: 'Dashboard', icon: LayoutDashboard },
  { to: '/strategies', label: 'Strategies', icon: Brain },
  { to: '/trades', label: 'Trades', icon: ArrowLeftRight },
  { to: '/research', label: 'Research', icon: FlaskConical },
  { to: '/risk', label: 'Risk', icon: Shield },
  { to: '/performance', label: 'Performance', icon: TrendingUp },
  { to: '/services', label: 'Services', icon: Server },
  { to: '/logs', label: 'Logs', icon: FileText },
  { to: '/approvals', label: 'Approvals', icon: CheckCircle },
  { to: '/settings', label: 'Settings', icon: Settings },
]

export function Sidebar() {
  return (
    <aside className="fixed left-0 top-0 z-40 flex h-screen w-60 flex-col bg-slate-900 text-slate-300">
      <div className="flex h-16 items-center gap-2 border-b border-slate-700 px-5">
        <TrendingUp className="h-6 w-6 text-emerald-400" />
        <span className="text-lg font-semibold text-white">Trading System</span>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {navItems.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === '/'}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? 'bg-slate-800 text-white'
                  : 'text-slate-400 hover:bg-slate-800/50 hover:text-white'
              }`
            }
          >
            <Icon className="h-5 w-5 shrink-0" />
            {label}
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-slate-700 px-5 py-3 text-xs text-slate-500">
        v0.1.0
      </div>
    </aside>
  )
}
