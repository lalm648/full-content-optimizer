"use client";

import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { api, setToken } from "@/lib/api";

type User = {
  id: string;
  email: string;
  full_name: string;
  role: string;
  permissions: string[];
  totp_enabled?: boolean;
};

type LoginInput = {
  email: string;
  password: string;
  totp_code?: string;
};

type AuthContextValue = {
  status: "loading" | "authenticated" | "unauthenticated";
  user: User | null;
  login: (input: LoginInput) => Promise<void>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthContextValue["status"]>("loading");
  const [user, setUser] = useState<User | null>(null);

  async function refreshUser() {
    try {
      const me = await api.get<User>("/api/auth/me");
      setUser(me);
      setStatus("authenticated");
    } catch {
      setUser(null);
      setStatus("unauthenticated");
    }
  }

  useEffect(() => {
    refreshUser();
  }, []);

  async function login(input: LoginInput) {
    const data = await api.post<{
      access_token: string;
      user: User;
    }>("/api/auth/login", input);
    setToken(data.access_token);
    setUser(data.user);
    setStatus("authenticated");
  }

  async function logout() {
    try {
      await api.post("/api/auth/logout");
    } finally {
      setToken(null);
      setUser(null);
      setStatus("unauthenticated");
    }
  }

  const value = useMemo(
    () => ({ status, user, login, logout, refreshUser }),
    [status, user],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return value;
}
