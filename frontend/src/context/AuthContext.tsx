import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';

export const API_URL = 'http://localhost:8000/api/v1';

interface User {
    id: string;
    email: string;
    name: string;
}

interface AuthContextType {
    user: User | null;
    token: string | null;
    login: (token: string, refresh?: string) => Promise<void>;
    logout: (reason?: 'expired' | 'manual') => void;
    isAuthenticated: boolean;
    isLoading: boolean;
    sessionExpired: boolean;
}

const AuthContext = createContext<AuthContextType>({
    user: null,
    token: null,
    login: async () => { },
    logout: () => { },
    isAuthenticated: false,
    isLoading: true,
    sessionExpired: false,
});

function decodeJwtPayload(token: string): Record<string, any> | null {
    try {
        const base64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        return JSON.parse(atob(base64));
    } catch {
        return null;
    }
}

// Kept in memory only: it renews the login while the app is open, so that a
// long match is not interrupted when the one-hour token runs out.
let refreshToken: string | null = null;

async function renew(): Promise<string | null> {
    if (!refreshToken) return null;
    try {
        const res = await fetch(`${API_URL}/auth/refresh`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ refresh_token: refreshToken }),
        });
        if (!res.ok) return null;
        const d = await res.json();
        refreshToken = d.refresh_token;
        return d.access_token;
    } catch {
        return null;
    }
}

function msUntilExpiry(token: string): number {
    const payload = decodeJwtPayload(token);
    if (!payload?.exp) return 0;
    return payload.exp * 1000 - Date.now();
}

async function fetchMe(token: string): Promise<User | null> {
    try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 5000);

        const res = await fetch(`${API_URL}/auth/me`, {
            headers: { Authorization: `Bearer ${token}` },
            signal: controller.signal,
        });
        clearTimeout(timeoutId);

        if (!res.ok) return null;
        return await res.json();
    } catch {
        return null;
    }
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const [token, setToken] = useState<string | null>(() => {
        try {
            return localStorage.getItem('token');
        } catch {
            return null;
        }
    });
    const [user, setUser] = useState<User | null>(null);
    const [isLoading, setIsLoading] = useState(true);
    const [sessionExpired, setSessionExpired] = useState(false);

    const logout = useCallback((reason?: 'expired' | 'manual') => {
        try {
            localStorage.removeItem('token');
        } catch { }
        refreshToken = null;
        setToken(null);
        setUser(null);
        if (reason === 'expired') setSessionExpired(true);
    }, []);

    useEffect(() => {
        let timer: number | undefined;
        let mounted = true;

        const validateToken = async () => {
            if (!token) {
                if (mounted) {
                    setUser(null);
                    setIsLoading(false);
                }
                return;
            }

            const remaining = msUntilExpiry(token);
            if (remaining <= 0) {
                if (mounted) logout('expired');
                if (mounted) setIsLoading(false);
                return;
            }

            try {
                const u = await fetchMe(token);
                if (mounted) {
                    if (u) {
                        setUser(u);
                    } else {
                        logout('expired');
                    }
                    setIsLoading(false);
                }
            } catch {
                if (mounted) {
                    logout('expired');
                    setIsLoading(false);
                }
            }

            // Renew the login 5 minutes before it runs out; log out only when
            // that keeps failing.
            const attempt = async () => {
                const fresh = await renew();
                if (!mounted) return;
                if (fresh) {
                    try { localStorage.setItem('token', fresh); } catch { }
                    setToken(fresh);
                } else if (msUntilExpiry(token) < 60_000) {
                    logout('expired');
                } else {
                    timer = window.setTimeout(attempt, 30_000);
                }
            };
            if (mounted) timer = window.setTimeout(attempt, Math.max(1000, remaining - 300_000));
        };

        validateToken();

        return () => {
            mounted = false;
            if (timer) clearTimeout(timer);
        };
    }, [token, logout]);

    const login = async (newToken: string, newRefresh?: string) => {
        refreshToken = newRefresh ?? null;
        try {
            localStorage.setItem('token', newToken);
        } catch { }
        setSessionExpired(false);
        setToken(newToken);
        const u = await fetchMe(newToken);
        if (u) setUser(u);
    };

    return (
        <AuthContext.Provider value={{
            user,
            token,
            login,
            logout,
            isAuthenticated: !!user && !!token,
            isLoading,
            sessionExpired,
        }}>
            {children}
        </AuthContext.Provider>
    );
};

export const useAuth = () => useContext(AuthContext);
