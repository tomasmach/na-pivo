/**
 * Privacy-safe UI interaction analytics.
 *
 * Targets and actions are closed enums. Callers must never derive either value
 * from visible copy, accessibility labels, route params or user-provided data.
 */

import { telemetrySessionGeneration, trackClientEvent } from './telemetryClient';

export const UI_INTERACTION_TARGETS = [
  'tab_compass',
  'tab_beer',
  'tab_friends',
  'tab_profile',
  'compass_mode_nearest',
  'compass_mode_surprise',
  'compass_map_open',
  'compass_return',
  'compass_filters_open',
  'compass_filters_apply',
  'compass_filters_clear',
  'compass_more_open',
  'compass_settings_open',
  'compass_add_pub_open',
  'compass_pub_card_open',
  'compass_pub_reveal',
  'compass_directions_open',
  'compass_reroll',
  'compass_skip',
  'compass_focus_clear',
  'compass_report_open',
  'compass_rename_open',
  'map_pub_select',
  'map_live_select',
  'map_layer_all',
  'map_layer_visited',
  'map_layer_friends',
  'map_locate',
  'map_more_open',
  'map_pub_detail_open',
  'map_list_open',
  'map_aim_compass',
  'map_add_pub_open',
  'beer_counter_segment',
  'beer_diary_segment',
  'beer_counter_more',
  'beer_stats_open',
  'counter_place_open',
  'counter_add_drink_open',
  'counter_repeat_drink',
  'counter_drink_form_submit',
  'counter_menu_scan_open',
  'counter_finish_open',
  'counter_resume',
  'counter_share_friends',
  'diary_evening_open',
  'diary_historical_open',
  'diary_retry',
  'profile_edit_open',
  'profile_more_open',
  'profile_badges_open',
  'profile_code_open',
  'profile_signup_open',
  'profile_photos_open',
  'profile_settings_open',
  'profile_leaderboards_open',
  'profile_friends_manage_open',
  'settings_more_open',
  'settings_distance_change',
  'settings_hide_closed',
  'settings_prefer_rated',
  'settings_hide_names',
  'settings_pub_reminders',
  'settings_beer_reminders',
  'settings_haptics',
  'settings_sound',
  'settings_water_nudge',
  'settings_marketing_emails',
  'settings_account_open',
  'settings_navigation_google',
  'settings_navigation_mapy',
  'onboarding_next',
  'onboarding_skip',
  'onboarding_auth_open',
  'auth_login_mode',
  'auth_register_mode',
  'auth_email_submit',
  'auth_apple_submit',
  'auth_google_submit',
  'auth_reset_open',
  'auth_reset_submit',
  'add_pub_location',
  'add_pub_submit',
  'add_pub_cancel',
  'friends_more_open',
  'friends_manage_open',
  'friends_profile_open',
  'friends_request_accept',
  'friends_request_decline',
  'friends_push_enable',
  'friends_end_broadcast',
  'friends_load_more',
  'friends_taproom_open',
  'friends_leaderboards_open',
  'friends_photo_contest_open',
  'community_nearby_tab',
  'community_mine_tab',
  'community_create_tab',
  'community_locate',
  'community_publish',
  'community_join_request',
  'community_leave',
  'community_cancel_request',
  'community_request_accept',
  'community_request_decline',
  'community_cancel_event',
  'community_report',
  'beer_year_share',
  'friend_invite_share',
  'friend_invite_copy',
  'friend_request_send',
  'parta_activity_share',
  'parta_reaction_add',
  'photo_contest_enter',
  'photo_contest_vote',
  'counter_contest_nudge_open',
  'counter_contest_nudge_dismiss',
  'first_beer_prompt',
  'night_publish',
  'night_unpublish',
  'night_react',
] as const;

export type UiInteractionTarget = (typeof UI_INTERACTION_TARGETS)[number];

export const UI_INTERACTION_ACTIONS = [
  'tap',
  'select',
  'toggle_on',
  'toggle_off',
  'submit',
  'success',
  'failure',
  'cancel',
  'retry',
  'share',
  'accept',
  'decline',
  'load_more',
  'shown',
] as const;

export type UiInteractionAction = (typeof UI_INTERACTION_ACTIONS)[number];

export function trackUiInteraction(
  target: UiInteractionTarget,
  action: UiInteractionAction = 'tap',
  mode?: 'image' | 'link',
): void {
  void trackClientEvent({
    event: 'ui_interaction',
    context: mode ? { target, action, mode } : { target, action },
  });
}

const REPEATED_INTERACTION_WINDOW_MS = 5_000;
const repeatedInteractionCounts = new Map<string, number>();

/**
 * For buttons people tap in quick bursts (skip, reroll). Taps within one window
 * are sent as a single event with `count`, so flipping through pubs cannot
 * flood /v1/client-events into its rate limit.
 */
export function trackRepeatedUiInteraction(
  target: UiInteractionTarget,
  action: UiInteractionAction = 'tap',
): void {
  const generation = telemetrySessionGeneration();
  const key = `${generation}:${target}:${action}`;
  const pending = repeatedInteractionCounts.get(key);
  if (pending !== undefined) {
    repeatedInteractionCounts.set(key, pending + 1);
    return;
  }
  repeatedInteractionCounts.set(key, 1);
  setTimeout(() => {
    const count = repeatedInteractionCounts.get(key) ?? 1;
    repeatedInteractionCounts.delete(key);
    // The account changed within the window: drop these taps rather than
    // credit them to the account that is signed in now.
    if (telemetrySessionGeneration() !== generation) return;
    void trackClientEvent({
      event: 'ui_interaction',
      context: { target, action, count },
    });
  }, REPEATED_INTERACTION_WINDOW_MS);
}
