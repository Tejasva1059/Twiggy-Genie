export type DietType = 'veg' | 'nonveg' | 'jain' | 'eggetarian';
export type CityType = 'Bengaluru' | 'Mumbai' | 'Delhi' | 'Hyderabad' | 'Chennai' | 'Pune';
export type AllergenType = 'peanut' | 'tree_nut' | 'dairy' | 'gluten' | 'soy' | 'egg' | 'shellfish';
export type LanguageType = 'en' | 'hinglish' | 'hi';

export interface Profile {
  diet: DietType;
  allergens: string[];
  city: CityType;
  budget: number;
  address?: string | null;
  lat?: number | null;
  lng?: number | null;
}

export interface ProfileUpdateResponse extends Profile {
  cart_valid: boolean;
  incompatible_items: Array<Record<string, unknown>>;
  message?: string | null;
}

export interface Preferences {
  favourite_cuisines: string[];
  favourite_dishes: string[];
  favourite_restaurants: string[];
  preferred_spice: number | null;
  min_budget: number | null;
  max_budget: number | null;
  preferred_max_eta: number | null;
  preferred_language: LanguageType;
  personalization_enabled: boolean;
  derived_from_history: {
    order_count?: number;
    top_cuisines?: string[];
    top_dishes?: string[];
    top_restaurants?: string[];
  };
}

export interface Dish {
  dish_id: string;
  restaurant_id: string;
  restaurant: string;
  city?: string;
  cuisine?: string;
  name: string;
  price: number;
  diet: 'veg' | 'jain' | 'egg' | 'nonveg';
  veg_type?: 'veg' | 'egg' | 'nonveg';
  spice: number;
  allergens: string[];
  rating: number;
  restaurant_rating?: number;
  jain_friendly: boolean;
  delivery_eta_minutes?: number;
  eta?: number;
  recommendation_reason?: string | null;
  index?: number;
}

export interface Cart {
  items: Dish[];
  quantities: Record<string, number>;
  total: number;
  confirmation_id?: string | null;
  requires_second_confirmation?: boolean;
  restaurant_id?: string | null;
  restaurant_name?: string | null;
  line_totals?: Record<string, number>;
  subtotal?: number;
  remaining_budget?: number;
  estimated_delivery_time?: number;
}

export type OrderStatus =
  | 'PLACED'
  | 'ACCEPTED'
  | 'PREPARING'
  | 'OUT_FOR_DELIVERY'
  | 'DELIVERED'
  | 'CANCELLED';

export interface Order {
  order_id: string;
  cart: Cart;
  status: OrderStatus;
  eta_minutes?: number;
  estimated_delivery_time?: number;
  created?: number;
  created_at?: number;
  cancelled?: boolean;
  cancellable?: boolean;
  is_group_order?: boolean;
  group_id?: string | null;
  is_owner?: boolean;
  restaurant_id?: string | null;
  restaurant_name?: string | null;
  total_amount?: number;
  delivery_address?: string | null;
}

export interface ConversationInfo {
  conversation_id: string;
  title: string;
  status: string;
  created_at: number;
  updated_at: number;
  last_activity_at: number;
}

export interface ChatMessageItem {
  id: number;
  conversation_id: string;
  role: 'user' | 'assistant';
  content: string;
  created_at: number;
  metadata?: { order_id?: string };
}

export interface ToolTraceStep {
  id: string;
  name: string;
  label: string;
  status: 'running' | 'completed' | 'failed';
  startedAt: number;
  durationMs?: number;
}

export type ConfirmationActionType =
  | 'place_order'
  | 'high_value_stage1'
  | 'high_value_stage2'
  | 'budget_approval'
  | 'cancel_order';

export interface ConfirmationPrompt {
  prompt_id: string;
  conversation_id: string;
  action: ConfirmationActionType;
  requires_second_confirmation?: boolean;
  total?: number;
  summary?: string;
  expires_at?: number;
  acknowledged: boolean;
  consumed: boolean;
  expired: boolean;
  invalidatedReason?: string;
}

export interface UIMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: number;
  tools?: ToolTraceStep[];
  recommendations?: Dish[];
  confirmation?: ConfirmationPrompt;
  trackedOrderId?: string;
  streaming?: boolean;
  error?: boolean;
}

export type GroupStatus = 'OPEN' | 'LOCKED' | 'ORDERED' | 'CANCELLED' | 'EXPIRED';

export interface GroupMemberView {
  uid: number;
  display_name: string;
  role: 'owner' | 'member';
  joined_at: number;
  subtotal: number;
}

export interface GroupCartItemView {
  id: number;
  dish_id: string;
  name: string;
  price: number;
  diet: string;
  jain_friendly: boolean;
  spice: number;
  allergens: string[];
  quantity: number;
  line_total: number;
  intended_uid: number;
  intended_name: string;
  is_shared: boolean;
  shared_with: number[];
}

export interface GroupInviteView {
  invite_id: string;
  max_participants: number;
  revoked: boolean;
  expires_at: number;
  created_at: number;
}

export interface GroupActivityView {
  id: number;
  event_type: string;
  summary: string;
  created_at: number;
}

export interface GroupOrderView {
  group_id: string;
  name: string;
  owner_uid: number;
  viewer_uid?: number;
  is_owner: boolean;
  restaurant_id?: string | null;
  restaurant_name?: string | null;
  city: string;
  group_budget: number;
  remaining_budget: number;
  status: GroupStatus;
  cart_version: number;
  total: number;
  eta_minutes: number;
  order_id?: string | null;
  delivery_address?: string | null;
  created_at: number;
  expires_at: number;
  members: GroupMemberView[];
  items: GroupCartItemView[];
  invitations: GroupInviteView[];
  activity: GroupActivityView[];
}

export interface GroupCheckoutPreview {
  group_id: string;
  confirmation_id: string;
  requires_second_confirmation: boolean;
  restaurant_id: string;
  restaurant_name: string;
  participants: GroupMemberView[];
  items: GroupCartItemView[];
  total: number;
  eta_minutes: number;
  delivery_address?: string | null;
  cart_version: number;
  expires_at: number;
}

export interface GroupPlaceOrderResponse {
  group_id: string;
  status: string;
  order_id?: string | null;
  confirmation_id?: string | null;
  requires_second_confirmation: boolean;
  total: number;
  message: string;
}
