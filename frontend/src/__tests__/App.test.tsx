import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AuthView } from '../components/AuthView';
import { CartSidebar } from '../components/CartSidebar';
import { ConfirmationCard } from '../components/ConfirmationCard';
import { sanitizeTextForSpeech } from '../hooks/useSpeech';
import { renderSafeMarkdown } from '../utils/format';

describe('Twiggy Genie Frontend Components', () => {
  it('renders AuthView tabs and toggles password visibility', () => {
    render(<AuthView onAuthenticated={() => {}} />);
    expect(screen.getByText('Twiggy Genie')).toBeInTheDocument();
    const pwdInput = screen.getByLabelText('Password') as HTMLInputElement;
    expect(pwdInput.type).toBe('password');
    fireEvent.click(screen.getByLabelText('Show password'));
    expect(pwdInput.type).toBe('text');
    fireEvent.click(screen.getByText('Demo Mode'));
    expect(screen.getByText('Instant Demo Account')).toBeInTheDocument();
  });

  it('sanitizes HTML in renderSafeMarkdown to prevent XSS', () => {
    const html = renderSafeMarkdown('Hello <script>alert(1)</script> **world**');
    expect(html).not.toContain('<script>');
    expect(html).toContain('&lt;script&gt;');
    expect(html).toContain('<strong>world</strong>');
  });

  it('renders CartSidebar with empty state and guardrails summary', () => {
    render(
      <CartSidebar
        cart={{ items: [], quantities: {}, total: 0 }}
        profile={{ diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 }}
        onUpdateQty={() => {}}
        onClearCart={() => {}}
        onReviewOrder={() => {}}
      />
    );
    expect(screen.getByText('Your cart is empty')).toBeInTheDocument();
    expect(screen.getByText(/Excluding: peanut/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Review Order/i })).toBeDisabled();
  });

  it('disables ConfirmationCard buttons and shows reason when invalidated', () => {
    render(
      <ConfirmationCard
        prompt={{
          prompt_id: 'prm_1',
          conversation_id: 'conv_1',
          action: 'place_order',
          total: 250,
          acknowledged: true,
          consumed: false,
          expired: true,
          invalidatedReason: 'Cart changed. Please request a new preview.',
        }}
        onConfirm={() => {}}
        onDecline={() => {}}
      />
    );
    expect(screen.getByText('Cart changed. Please request a new preview.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Confirm/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Decline/i })).toBeDisabled();
  });

  it('sanitizes markdown and bearer tokens for speech synthesis', () => {
    const clean = sanitizeTextForSpeech('Here is **Paneer Tikka** `D0001` Bearer secret_tok');
    expect(clean).toBe('Here is Paneer Tikka D0001');
  });
});
