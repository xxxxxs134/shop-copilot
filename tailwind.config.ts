import type { Config } from 'tailwindcss';

const config: Config = {
  content: ['./app/**/*.{ts,tsx}', './components/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        brand: {
          50: '#eff6ff',
          100: '#dbeafe',
          200: '#bfdbfe',
          300: '#93c5fd',
          400: '#60a5fa',
          500: '#3b82f6',
          600: '#2563eb',
          700: '#1d4ed8',
          800: '#1e40af',
        },
        // 对比度校准（WCAG AA ≥ 4.5:1，含 surface-muted 背景上的 muted/subtle 文案）
        ink: { DEFAULT: '#0f172a', muted: '#475569', subtle: '#5f6b7c' },
        surface: { DEFAULT: '#ffffff', muted: '#f8fafc', subtle: '#f1f5f9' },
        line: { DEFAULT: '#e2e8f0', strong: '#cbd5e1' },
        success: '#047857',
        warning: '#b45309',
        danger: '#dc2626',
        info: '#0369a1',
      },
      borderRadius: {
        card: '0.75rem',
        control: '0.5rem',
      },
      boxShadow: {
        card: '0 1px 2px 0 rgb(15 23 42 / 0.04), 0 1px 3px 0 rgb(15 23 42 / 0.06)',
      },
    },
  },
  plugins: [],
};

export default config;
