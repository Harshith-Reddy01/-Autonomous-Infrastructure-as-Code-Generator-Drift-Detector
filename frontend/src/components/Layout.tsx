"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Activity, AlertTriangle, CheckCircle, Cloud, DollarSign, FileCode, GitBranch, LayoutDashboard, Network, Shield, TrendingUp, Users } from "lucide-react";

const links = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard, role: "viewer" },
  { href: "/topology", label: "Topology", icon: Network, role: "viewer" },
  { href: "/drift", label: "Drift", icon: GitBranch, role: "viewer" },
  { href: "/compliance", label: "Compliance", icon: Shield, role: "viewer" },
  { href: "/blast", label: "Blast Radius", icon: TrendingUp, role: "operator" },
  { href: "/timeline", label: "Timeline", icon: Activity, role: "viewer" },
  { href: "/approvals", label: "Approvals", icon: CheckCircle, role: "viewer" },
  { href: "/nl-to-iac", label: "NL → IaC", icon: FileCode, role: "operator" },
  { href: "/policies", label: "Policies", icon: AlertTriangle, role: "viewer" },
  { href: "/cost", label: "Cost", icon: DollarSign, role: "viewer" },
];

export function Sidebar() {
  const pathname = usePathname();
  return (
    <aside className="w-56 bg-slate-900 border-r border-slate-800 flex flex-col">
      <div className="p-4 border-b border-slate-800">
        <div className="flex items-center gap-2">
          <Cloud className="w-6 h-6 text-blue-400" />
          <div>
            <div className="font-semibold text-sm">IaC Drift</div>
            <div className="text-xs text-slate-500">Detector</div>
          </div>
        </div>
      </div>
      <nav className="flex-1 p-2 space-y-0.5">
        {links.map((link) => {
          const Icon = link.icon;
          const active = pathname === link.href;
          return (
            <Link key={link.href} href={link.href} className={`flex items-center gap-3 px-3 py-2 rounded text-sm transition ${active ? "bg-blue-600 text-white" : "text-slate-300 hover:bg-slate-800"}`}>
              <Icon className="w-4 h-4" />{link.label}
            </Link>
          );
        })}
      </nav>
      <div className="p-3 border-t border-slate-800 text-xs text-slate-500">v1.0.0</div>
    </aside>
  );
}
