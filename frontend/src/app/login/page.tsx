"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { Cloud, KeyRound, Loader2, Shield } from "lucide-react";
import toast from "react-hot-toast";
import { loginLocal, loginWithKeycloak, useAuthStore } from "@/lib";

export default function Login() {
  const router = useRouter();
  const { login } = useAuthStore();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("admin");
  const [loading, setLoading] = useState(false);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    try {
      const { access_token, user } = await loginLocal(username, password);
      login(access_token, user);
      toast.success(`Welcome ${user.username}`);
      router.push("/");
    } catch (err: any) {
      toast.error(err.response?.data?.detail || "Invalid credentials");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-950 via-slate-900 to-slate-950 p-4">
      <div className="w-full max-w-md">
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-16 h-16 bg-blue-600 rounded-2xl mb-4"><Cloud className="w-8 h-8 text-white" /></div>
          <h1 className="text-3xl font-bold">IaC Drift Detector</h1>
          <p className="text-slate-400 mt-2">Autonomous infrastructure management</p>
        </div>
        <div className="bg-slate-900/70 backdrop-blur border border-slate-800 rounded-2xl p-8">
          <h2 className="text-xl font-semibold mb-6">Sign in</h2>
          <button onClick={loginWithKeycloak} className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-blue-600 hover:bg-blue-700 rounded-lg mb-6"><Shield className="w-5 h-5" /> Sign in with SSO</button>
          <div className="relative my-6"><div className="absolute inset-0 flex items-center"><div className="w-full border-t border-slate-700" /></div><div className="relative flex justify-center text-xs"><span className="bg-slate-900 px-2 text-slate-500">or dev credentials</span></div></div>
          <form onSubmit={handleLogin} className="space-y-4">
            <input type="text" value={username} onChange={(e) => setUsername(e.target.value)} className="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2.5" required />
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2.5" required />
            <button type="submit" disabled={loading} className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 rounded-lg">
              {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <KeyRound className="w-4 h-4" />} Sign in
            </button>
          </form>
          <div className="mt-6 p-3 bg-slate-800/50 rounded-lg text-xs text-slate-400">
            <div>admin/admin · operator/operator · viewer/viewer</div>
          </div>
        </div>
      </div>
    </div>
  );
}
