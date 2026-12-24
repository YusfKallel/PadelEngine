import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { Network, ArrowRight, AlertCircle } from 'lucide-react';

const API_URL = 'http://localhost:8000/api/v1';


const Signup: React.FC = () => {
    const [name, setName] = useState('');
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [error, setError] = useState('');
    const [isLoading, setIsLoading] = useState(false);

    const { login } = useAuth();
    const navigate = useNavigate();

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        setIsLoading(true);
        setError('');

        try {
            const response = await fetch(`${API_URL}/auth/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name, email, password }),
            });

            const data = await response.json();

            if (!response.ok) {
                setError(data.detail || 'Registration failed.');
                return;
            }

            if (data.access_token) {
                await login(data.access_token, data.refresh_token);
                navigate('/');
            }
        } catch {
            setError('Cannot reach the server. Make sure the backend is running on port 8000.');
        } finally {
            setIsLoading(false);
        }
    };

    return (
        <div className="min-h-screen bg-[#0d0d0d] p-4 md:p-8 flex items-center justify-center">
            <div className="w-full max-w-md">
                {/* Header */}
                <div className="flex items-center gap-3 mb-10">
                    <img src="/padelengine.png" alt="PadelEngine" className="w-16 h-16 object-contain rounded" />
                    <div>
                        <h1 className="text-xl font-semibold tracking-tight text-[#f4f4f4]">PadelEngine</h1>
                        <p className="text-[10px] font-medium text-[#c6c6c6] tracking-widest uppercase">New Account</p>
                    </div>
                </div>

                <div className="bg-[#161616] border border-[#393939] p-8 relative overflow-hidden">
                    <div className="absolute top-0 left-0 w-full h-1 bg-[#0f62fe]" />

                    <h2 className="text-2xl font-semibold text-[#f4f4f4] mb-2 tracking-tight">Register Club Admin</h2>
                    <p className="text-[#8d8d8d] text-sm mb-6">Create an administrator account for your facility.</p>

                    {error && (
                        <div className="mb-6 p-4 bg-[#da1e28]/10 border-l-4 border-[#da1e28] flex items-start gap-3">
                            <AlertCircle className="w-5 h-5 text-[#da1e28] shrink-0 mt-0.5" />
                            <p className="text-sm text-[#f4f4f4]">{error}</p>
                        </div>
                    )}

                    <form onSubmit={handleSubmit} className="space-y-6">
                        <div className="space-y-2">
                            <label className="text-sm font-medium tracking-wide text-[#f4f4f4]">Full Name</label>
                            <input
                                type="text"
                                required
                                value={name}
                                onChange={(e) => setName(e.target.value)}
                                className="w-full bg-[#0d0d0d] border-b-2 border-transparent border-b-[#525252] focus:border-b-[#0f62fe] text-white p-3 outline-none transition-colors"
                                placeholder="Jane Doe"
                            />
                        </div>

                        <div className="space-y-2">
                            <label className="text-sm font-medium tracking-wide text-[#f4f4f4]">Email Address</label>
                            <input
                                type="email"
                                required
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
                                className="w-full bg-[#0d0d0d] border-b-2 border-transparent border-b-[#525252] focus:border-b-[#0f62fe] text-white p-3 outline-none transition-colors"
                                placeholder="admin@padelclub.com"
                            />
                        </div>

                        <div className="space-y-2">
                            <label className="text-sm font-medium tracking-wide text-[#f4f4f4]">Password <span className="text-[#525252] font-normal">(min 8 chars)</span></label>
                            <input
                                type="password"
                                required
                                minLength={8}
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                className="w-full bg-[#0d0d0d] border-b-2 border-transparent border-b-[#525252] focus:border-b-[#0f62fe] text-white p-3 outline-none transition-colors"
                                placeholder="••••••••"
                            />
                        </div>

                        <button
                            type="submit"
                            disabled={isLoading}
                            className="w-full bg-[#0f62fe] text-white p-4 font-semibold tracking-wide hover:bg-[#0353e9] transition-colors flex items-center justify-between group disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                            <span>{isLoading ? 'PROVISIONING...' : 'REGISTER'}</span>
                            <ArrowRight className="w-5 h-5 group-hover:translate-x-1 transition-transform" />
                        </button>
                    </form>

                    <div className="mt-8 pt-6 border-t border-[#393939] text-sm text-[#8d8d8d]">
                        Already registered?{' '}
                        <Link to="/login" className="text-[#0f62fe] hover:underline font-medium">
                            Return to Login
                        </Link>
                    </div>
                </div>
            </div>
        </div>
    );
};

export default Signup;
