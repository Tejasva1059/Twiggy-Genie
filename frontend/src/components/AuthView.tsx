import React, { useState } from 'react';
import { Eye, EyeOff, Loader2, Sparkles, AlertCircle } from 'lucide-react';
import { api, ApiError } from '../api/client';
import { AllergenType, CityType, DietType } from '../types';
import { BrandLogo } from './BrandLogo';

const CITIES: CityType[] = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const DIETS: { value: DietType; label: string }[] = [
  { value: 'veg', label: 'Vegetarian' },
  { value: 'jain', label: 'Jain' },
  { value: 'eggetarian', label: 'Eggetarian' },
  { value: 'nonveg', label: 'Non-Vegetarian' },
];
const ALLERGENS: { value: AllergenType; label: string }[] = [
  { value: 'peanut', label: 'Peanut' },
  { value: 'tree_nut', label: 'Tree Nuts' },
  { value: 'dairy', label: 'Dairy' },
  { value: 'gluten', label: 'Gluten' },
  { value: 'soy', label: 'Soy' },
  { value: 'egg', label: 'Egg' },
  { value: 'shellfish', label: 'Shellfish' },
];

interface AuthViewProps {
  sessionExpired?: boolean;
  onAuthenticated: (token: string) => void;
}

export const AuthView: React.FC<AuthViewProps> = ({ sessionExpired, onAuthenticated }) => {
  const [tab, setTab] = useState<'login' | 'signup' | 'demo'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [city, setCity] = useState<CityType>('Bengaluru');
  const [address, setAddress] = useState('');
  const [diet, setDiet] = useState<DietType>('veg');
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState<string>('500');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(
    sessionExpired ? 'Your session has expired. Please sign in again.' : null
  );

  const toggleAllergen = (a: string) => {
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    const parsedBudget = Number(budget);
    if (tab !== 'login' && (!Number.isFinite(parsedBudget) || parsedBudget <= 0)) {
      setError('Please enter a valid positive budget in INR.');
      return;
    }

    setLoading(true);
    try {
      if (tab === 'login') {
        if (!email.trim() || !password) {
          setError('Email and password are required.');
          setLoading(false);
          return;
        }
        const res = await api.login({ email: email.trim(), password });
        onAuthenticated(res.token);
      } else if (tab === 'signup') {
        if (!email.trim() || password.length < 10 || password.length > 128) {
          setError('Valid email and password (10 to 128 characters) are required.');
          setLoading(false);
          return;
        }
        const res = await api.signup({
          email: email.trim(),
          password,
          city,
          address: address.trim(),
          diet,
          allergens,
          budget: Math.round(parsedBudget),
        });
        onAuthenticated(res.token);
      } else {
        const res = await api.createDemoToken({
          city,
          diet,
          allergens,
          budget: Math.round(parsedBudget),
        });
        onAuthenticated(res.token);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Unable to connect to Twiggy Genie. Please try again.');
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F8F9FB] px-4 py-8">
      <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
        <div className="mb-6 flex justify-center">
          <BrandLogo size="lg" />
        </div>

        <div
          className="mb-6 grid grid-cols-3 rounded-xl bg-slate-100 p-1 text-sm font-medium"
          role="tablist"
          aria-label="Authentication mode"
        >
          {(
            [
              ['login', 'Sign In'],
              ['signup', 'Create Account'],
              ['demo', 'Demo Mode'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              onClick={() => {
                setTab(key);
                setError(null);
              }}
              className={`rounded-lg py-2 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B] ${
                tab === key
                  ? 'bg-white text-[#17212B] shadow-sm'
                  : 'text-[#64748B] hover:text-[#17212B]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {error && (
          <div
            role="alert"
            className="mb-4 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-[#DC2626]"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {tab !== 'demo' && (
            <>
              <div>
                <label htmlFor="auth-email" className="mb-1 block text-xs font-semibold text-[#17212B]">
                  Email address
                </label>
                <input
                  id="auth-email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm text-[#17212B] focus:border-[#FC641B] focus:outline-none focus:ring-2 focus:ring-[#FC641B]/20"
                />
              </div>

              <div>
                <label htmlFor="auth-password" className="mb-1 block text-xs font-semibold text-[#17212B]">
                  Password
                </label>
                <div className="relative">
                  <input
                    id="auth-password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete={tab === 'login' ? 'current-password' : 'new-password'}
                    required
                    minLength={tab === 'signup' ? 10 : undefined}
                    maxLength={tab === 'signup' ? 128 : undefined}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={tab === 'signup' ? '10 to 128 characters' : 'Enter password'}
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 pr-10 text-sm text-[#17212B] focus:border-[#FC641B] focus:outline-none focus:ring-2 focus:ring-[#FC641B]/20"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((s) => !s)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-[#64748B] hover:text-[#17212B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B]"
                  >
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
                {tab === 'signup' && (
                  <p className="mt-1 text-xs text-[#64748B]">
                    Password must be between 10 and 128 characters.
                  </p>
                )}
              </div>
            </>
          )}

          {tab === 'demo' && (
            <div className="rounded-xl border border-orange-200 bg-orange-50/70 px-3.5 py-2.5 text-xs text-[#17212B]">
              <div className="flex items-center gap-1.5 font-semibold text-[#FC641B]">
                <Sparkles className="h-3.5 w-3.5" />
                <span>Instant Demo Account</span>
              </div>
              <p className="mt-1 text-[#64748B]">
                Creates a fresh isolated session using your selected dietary, allergen, city, and budget preferences.
              </p>
            </div>
          )}

          {tab !== 'login' && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor="auth-city" className="mb-1 block text-xs font-semibold text-[#17212B]">
                    City
                  </label>
                  <select
                    id="auth-city"
                    value={city}
                    onChange={(e) => setCity(e.target.value as CityType)}
                    className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm text-[#17212B] focus:border-[#FC641B] focus:outline-none"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label htmlFor="auth-budget" className="mb-1 block text-xs font-semibold text-[#17212B]">
                    Default Budget (₹)
                  </label>
                  <input
                    id="auth-budget"
                    type="number"
                    min={1}
                    max={50000}
                    required
                    value={budget}
                    onChange={(e) => setBudget(e.target.value)}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2.5 text-sm text-[#17212B] focus:border-[#FC641B] focus:outline-none"
                  />
                </div>
              </div>

              {tab === 'signup' && (
                <div>
                  <label htmlFor="auth-address" className="mb-1 block text-xs font-semibold text-[#17212B]">
                    Delivery Address
                  </label>
                  <input
                    id="auth-address"
                    type="text"
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder="Indiranagar 100ft Road, Bengaluru"
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm text-[#17212B] focus:border-[#FC641B] focus:outline-none"
                  />
                </div>
              )}

              <div>
                <span className="mb-1.5 block text-xs font-semibold text-[#17212B]">Dietary Preference</span>
                <div className="grid grid-cols-2 gap-2">
                  {DIETS.map((d) => (
                    <button
                      key={d.value}
                      type="button"
                      onClick={() => setDiet(d.value)}
                      className={`rounded-xl border px-3 py-2 text-xs font-medium transition-colors ${
                        diet === d.value
                          ? 'border-[#FC641B] bg-orange-50 text-[#FC641B]'
                          : 'border-slate-200 bg-white text-[#64748B] hover:border-slate-300'
                      }`}
                    >
                      {d.label}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <span className="mb-1.5 block text-xs font-semibold text-[#17212B]">Allergens to Exclude</span>
                <div className="flex flex-wrap gap-1.5">
                  {ALLERGENS.map((a) => {
                    const active = allergens.includes(a.value);
                    return (
                      <button
                        key={a.value}
                        type="button"
                        onClick={() => toggleAllergen(a.value)}
                        aria-pressed={active}
                        className={`rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
                          active
                            ? 'border-[#DC2626] bg-red-50 text-[#DC2626]'
                            : 'border-slate-200 bg-white text-[#64748B] hover:border-slate-300'
                        }`}
                      >
                        {a.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            </>
          )}

          <button
            type="submit"
            disabled={loading}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#FC641B] px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-[#E55510] disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FC641B] focus-visible:ring-offset-2"
          >
            {loading && <Loader2 className="h-4 w-4 animate-spin" />}
            <span>
              {tab === 'login' ? 'Sign In' : tab === 'signup' ? 'Create Account' : 'Start Demo Session'}
            </span>
          </button>
        </form>
      </div>
    </div>
  );
};
