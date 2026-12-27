/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        brand: {
          orange: '#FC641B',
          orangeHover: '#E55510',
          dark: '#17212B',
          bg: '#F8F9FB',
          surface: '#FFFFFF',
          muted: '#64748B',
          positive: '#16A34A',
          danger: '#DC2626',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
      },
    },
  },
  plugins: [],
};
