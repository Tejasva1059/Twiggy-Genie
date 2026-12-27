import React, { useEffect, useState } from 'react';
import { Sliders, Trash2, User, X } from 'lucide-react';
import { api, ApiError } from '../api/client';
import {
  AllergenType,
  CityType,
  DietType,
  LanguageType,
  Preferences,
  Profile,
} from '../types';

const CITIES: CityType[] = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const DIETS: DietType[] = ['veg', 'jain', 'eggetarian', 'nonveg'];
const ALLERGENS: AllergenType[] = [
  'peanut',
  'tree_nut',
  'dairy',
  'gluten',
  'soy',
  'egg',
  'shellfish',
];

interface SettingsModalProps {
  open: boolean;
  initialTab?: 'profile' | 'preferences';
  profile: Profile | null;
  preferences: Preferences | null;
  onClose: () => void;
  onProfileUpdated: (p: Profile, message?: string | null) => void;
  onPreferencesUpdated: (prefs: Preferences) => void;
  onError: (msg: string) => void;
}

export const SettingsModal: React.FC<SettingsModalProps> = ({
  open,
  initialTab = 'profile',
  profile,
  preferences,
  onClose,
  onProfileUpdated,
  onPreferencesUpdated,
  onError,
}) => {
  const [tab, setTab] = useState<'profile' | 'preferences'>(initialTab);
  const [city, setCity] = useState<CityType>(profile?.city ?? 'Bengaluru');
  const [address, setAddress] = useState(profile?.address ?? '');
  const [diet, setDiet] = useState<DietType>(profile?.diet ?? 'veg');
  const [allergens, setAllergens] = useState<string[]>(profile?.allergens ?? []);
  const [budget, setBudget] = useState(String(profile?.budget ?? 500));

  const [cuisinesText, setCuisinesText] = useState(
    (preferences?.favourite_cuisines ?? []).join(', ')
  );
  const [dishesText, setDishesText] = useState(
    (preferences?.favourite_dishes ?? []).join(', ')
  );
  const [language, setLanguage] = useState<LanguageType>(
    preferences?.preferred_language ?? 'en'
  );
  const [spice, setSpice] = useState<string>(
    preferences?.preferred_spice !== null && preferences?.preferred_spice !== undefined
      ? String(preferences.preferred_spice)
      : ''
  );
  const [maxEta, setMaxEta] = useState<string>(
    preferences?.preferred_max_eta ? String(preferences.preferred_max_eta) : ''
  );
  const [personalization, setPersonalization] = useState<boolean>(
    preferences?.personalization_enabled ?? true
  );
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab, open]);

  useEffect(() => {
    if (profile) {
      setCity(profile.city);
      setAddress(profile.address ?? '');
      setDiet(profile.diet);
      setAllergens(profile.allergens);
      setBudget(String(profile.budget));
    }
  }, [profile]);

  useEffect(() => {
    if (preferences) {
      setCuisinesText(preferences.favourite_cuisines.join(', '));
      setDishesText(preferences.favourite_dishes.join(', '));
      setLanguage(preferences.preferred_language);
      setSpice(preferences.preferred_spice !== null ? String(preferences.preferred_spice) : '');
      setMaxEta(preferences.preferred_max_eta ? String(preferences.preferred_max_eta) : '');
      setPersonalization(preferences.personalization_enabled);
    }
  }, [preferences]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const res = await api.updateProfile({
        city,
        address: address.trim(),
        diet,
        allergens,
        budget: Math.max(1, Math.round(Number(budget) || 500)),
      });
      onProfileUpdated(res, res.message);
      onClose();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to update profile.');
    } finally {
      setSaving(false);
    }
  };

  const savePreferences = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const splitCsv = (s: string) =>
        s
          .split(',')
          .map((x) => x.trim())
          .filter(Boolean);
      const res = await api.updatePreferences({
        favourite_cuisines: splitCsv(cuisinesText),
        favourite_dishes: splitCsv(dishesText),
        preferred_language: language,
        preferred_spice: spice ? Number(spice) : null,
        preferred_max_eta: maxEta ? Number(maxEta) : null,
        personalization_enabled: personalization,
      });
      onPreferencesUpdated(res);
      onClose();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to update preferences.');
    } finally {
      setSaving(false);
    }
  };

  const clearPrefs = async () => {
    setSaving(true);
    try {
      await api.clearPreferences();
      const fresh = await api.getPreferences();
      onPreferencesUpdated(fresh);
    } catch (err) {
      onError(err instanceof ApiError ? err.message : 'Failed to clear preferences.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Profile and preferences"
    >
      <div className="w-full max-w-lg overflow-hidden rounded-2xl bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTab('profile')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold ${
                tab === 'profile' ? 'bg-orange-50 text-[#FC641B]' : 'text-[#64748B]'
              }`}
            >
              <User className="h-3.5 w-3.5" />
              Profile
            </button>
            <button
              type="button"
              onClick={() => setTab('preferences')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold ${
                tab === 'preferences' ? 'bg-orange-50 text-[#FC641B]' : 'text-[#64748B]'
              }`}
            >
              <Sliders className="h-3.5 w-3.5" />
              Preferences
            </button>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {tab === 'profile' ? (
          <form onSubmit={saveProfile} className="space-y-4 p-5 text-xs">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block font-semibold text-[#17212B]">City</label>
                <select
                  value={city}
                  onChange={(e) => setCity(e.target.value as CityType)}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                >
                  {CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block font-semibold text-[#17212B]">Default Budget (₹)</label>
                <input
                  type="number"
                  min={1}
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block font-semibold text-[#17212B]">Delivery Address</label>
              <input
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label className="mb-1 block font-semibold text-[#17212B]">Diet</label>
              <div className="grid grid-cols-4 gap-2">
                {DIETS.map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => setDiet(d)}
                    className={`rounded-xl border py-2 font-semibold capitalize ${
                      diet === d
                        ? 'border-[#FC641B] bg-orange-50 text-[#FC641B]'
                        : 'border-slate-200 text-[#64748B]'
                    }`}
                  >
                    {d}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label className="mb-1 block font-semibold text-[#17212B]">Allergens</label>
              <div className="flex flex-wrap gap-1.5">
                {ALLERGENS.map((a) => {
                  const active = allergens.includes(a);
                  return (
                    <button
                      key={a}
                      type="button"
                      onClick={() =>
                        setAllergens((prev) =>
                          prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
                        )
                      }
                      className={`rounded-full border px-2.5 py-1 font-medium ${
                        active
                          ? 'border-[#DC2626] bg-red-50 text-[#DC2626]'
                          : 'border-slate-200 text-[#64748B]'
                      }`}
                    >
                      {a}
                    </button>
                  );
                })}
              </div>
            </div>

            <button
              type="submit"
              disabled={saving}
              className="w-full rounded-xl bg-[#FC641B] py-2.5 text-sm font-semibold text-white hover:bg-[#E55510] disabled:opacity-50"
            >
              {saving ? 'Saving…' : 'Save Profile'}
            </button>
          </form>
        ) : (
          <form onSubmit={savePreferences} className="space-y-4 p-5 text-xs">
            <div className="flex items-center justify-between rounded-xl border border-slate-200 p-3">
              <div>
                <div className="font-semibold text-[#17212B]">Personalization Enabled</div>
                <div className="text-[#64748B]">
                  Use saved and non-cancelled order preferences when ranking dishes
                </div>
              </div>
              <input
                type="checkbox"
                checked={personalization}
                onChange={(e) => setPersonalization(e.target.checked)}
                aria-label="Enable personalization"
                className="h-4 w-4 accent-[#FC641B]"
              />
            </div>

            <div>
              <label className="mb-1 block font-semibold text-[#17212B]">
                Favourite Cuisines (comma-separated)
              </label>
              <input
                type="text"
                value={cuisinesText}
                onChange={(e) => setCuisinesText(e.target.value)}
                placeholder="South Indian, North Indian"
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label className="mb-1 block font-semibold text-[#17212B]">
                Favourite Dishes (comma-separated)
              </label>
              <input
                type="text"
                value={dishesText}
                onChange={(e) => setDishesText(e.target.value)}
                placeholder="Masala Dosa, Paneer Tikka"
                className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
              />
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="mb-1 block font-semibold text-[#17212B]">Language</label>
                <select
                  value={language}
                  onChange={(e) => setLanguage(e.target.value as LanguageType)}
                  className="w-full rounded-xl border border-slate-200 px-2.5 py-2 text-sm"
                >
                  <option value="en">English</option>
                  <option value="hinglish">Hinglish</option>
                  <option value="hi">Hindi</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block font-semibold text-[#17212B]">Spice (0–5)</label>
                <input
                  type="number"
                  min={0}
                  max={5}
                  value={spice}
                  onChange={(e) => setSpice(e.target.value)}
                  placeholder="Any"
                  className="w-full rounded-xl border border-slate-200 px-2.5 py-2 text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block font-semibold text-[#17212B]">Max ETA (min)</label>
                <input
                  type="number"
                  min={5}
                  value={maxEta}
                  onChange={(e) => setMaxEta(e.target.value)}
                  placeholder="Any"
                  className="w-full rounded-xl border border-slate-200 px-2.5 py-2 text-sm"
                />
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                type="button"
                disabled={saving}
                onClick={clearPrefs}
                className="inline-flex items-center gap-1 rounded-xl border border-red-200 px-3 py-2 font-semibold text-[#DC2626] hover:bg-red-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Clear Memory</span>
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-xl bg-[#FC641B] px-5 py-2 text-sm font-semibold text-white hover:bg-[#E55510] disabled:opacity-50"
              >
                {saving ? 'Saving…' : 'Save Preferences'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};
