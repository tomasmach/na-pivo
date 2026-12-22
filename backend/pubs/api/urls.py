"""
URL patterns for the pubs v1 API.

Routes
------
POST   pub-hours/   → PubHoursView
GET    pub-hours    → PubHoursView (one pub)
POST   pubs/        → UserAddedPubView
POST   pub-reports/ → PubReportView
POST   pub-name-corrections/ → PubNameCorrectionView
GET    pub-reports/blocked → BlockedPubReportsView
GET/POST pubs/suggest → PubLocationSuggestView
GET/POST pubs/geocode → PubLocationGeocodeView
GET    beer-brands/suggest → BeerBrandSuggestView
GET    drinks       → DrinksView
POST   drinks       → DrinksView
DELETE drinks/<client_id> → DrinksView
GET    release-notes → ReleaseNotesView
GET    health/      → HealthView
GET    ops/live     → OpsLiveView
GET    transit/stops → TransitStopsView
GET    transit/last-direct → TransitLastDirectView
"""

from django.urls import path

from .auth_views import (
    AppleAuthView,
    GoogleAuthView,
    LinkView,
    LoginView,
    LogoutView,
    RegisterView,
    RequestEmailVerificationView,
    RequestPasswordResetView,
    ResetPasswordLandingView,
    ResetPasswordView,
    SetPasswordView,
    UnlinkView,
    VerifyEmailView,
)
from .beer_watch_views import BeerWatchDetailView, BeerWatchesView, BeerWatchSettingsView
from .beers_nearby_views import BeersNearbyView
from .challenge_views import ChallengeListView
from .community_event_views import (
    CommunityEventCancelView,
    CommunityEventCollectionView,
    CommunityEventDetailView,
    CommunityEventDiscoveryView,
    CommunityEventJoinView,
    CommunityEventReportView,
    CommunityEventRequestDecisionView,
    CommunityEventTeamCollectionView,
    CommunityEventTeamDetailView,
    CommunityEventTeamMembershipView,
)
from .label_scan_views import BeerLabelScanView
from .ops_views import OpsLiveView
from .parta_views import (
    FriendCheerView,
    FriendPingView,
    PartaActivityView,
    PartaHomeCheckinView,
    PartaPlanRemindView,
    PartaPlansView,
)
from .party_views import (
    PartyEveningCollectionView,
    PartyEveningDetailView,
    PartyEveningDrinkView,
    PartyEveningEndView,
    PartyEveningHistoryView,
    PartyEveningJoinView,
    PartyEveningRecordView,
    PartyGameCollectionView,
    PartyGameEventView,
    party_game_stream,
)
from .piva_views import (
    BeerCollectionView,
    BeerRankingView,
    BeerReviewsView,
    BeerSearchView,
    BeerStyleVoteView,
    PubRankingView,
)
from .profil_views import AccountBadgeProgressView, AccountNightSummaryView, AccountXpEventsView
from .pub_beers_views import PubBeerBoardView, PubBeersLastWeekView
from .pub_event_views import PubEventView
from .pub_reach_views import PubReachView
from .pub_regulars_views import PubRegularsView
from .tour_invite_views import MyTourInviteListView, MyTourInviteView, TourInvitesView
from .tour_run_views import TourRunMemberView, TourRunPreviewView, TourRunView
from .tour_search_views import TourSearchView
from .tour_views import (
    PublicTourView,
    TourDetailView,
    TourListView,
    TourPublicationReportView,
    TourPublicationView,
    TourPubSearchView,
    TourShareView,
)
from .transit_views import TransitLastDirectView, TransitStopsView
from .views import (
    AccountAvatarView,
    AccountDeletionStatusView,
    AccountExportView,
    AccountMeView,
    AccountUGCConsentView,
    AccountView,
    BeerBrandSuggestView,
    BeerCheckInFeedView,
    BeerCheckInReactView,
    BeerCheckInView,
    BeerDetailView,
    BeerMemoryView,
    BeerPhotoView,
    BlockedPubReportsView,
    ClientEventsView,
    ContentReportView,
    DrinksView,
    FeedbackView,
    FollowDetailView,
    FollowView,
    FriendActivityReactView,
    FriendActivityRespondView,
    FriendBeerPhotosView,
    FriendBlockView,
    FriendDetailView,
    FriendDrinkFeedView,
    FriendDuelView,
    FriendInviteResolveView,
    FriendInviteView,
    FriendNotificationReadView,
    FriendRequestActionView,
    FriendRequestView,
    FriendsBeerPhotosFeedView,
    FriendSearchView,
    FriendSettingsView,
    FriendsLiveView,
    FriendsView,
    FriendTableView,
    HealthView,
    LeaderboardsView,
    MenuScanView,
    MyStatsView,
    MyWrappedView,
    NicknameAvailableView,
    PhotoContestEntryView,
    PhotoContestView,
    PhotoContestVoteView,
    PubAmenityKindsView,
    PubAmenityReadView,
    PubAmenityVoteView,
    PubCommunityView,
    PubFavoriteView,
    PubHoursView,
    PublishedNightCommentDeleteView,
    PublishedNightCommentView,
    PublishedNightDetailView,
    PublishedNightFeedView,
    PublishedNightReactView,
    PublishedNightView,
    PubLocationGeocodeView,
    PubLocationReverseGeocodeView,
    PubLocationSuggestView,
    PubNameCorrectionView,
    PubRatingView,
    PubReportView,
    PubsNearView,
    PubVisitedMarkView,
    PubVisitView,
    PushDeviceView,
    ReleaseNotesView,
    RestorePurchasesView,
    UserAddedPubView,
)
from .vycep_views import (
    BeerPhotosView,
    NightsSummaryView,
    PhotoContestEntryDetailView,
    PhotoContestRoundView,
)

urlpatterns = [
    path("tours", TourListView.as_view()),
    path("tours/<uuid:plan_id>", TourDetailView.as_view()),
    path("tours/<uuid:plan_id>/share", TourShareView.as_view()),
    path("tours/<uuid:plan_id>/publication", TourPublicationView.as_view()),
    path("tours/<uuid:plan_id>/invites", TourInvitesView.as_view()),
    path("tour-invites", MyTourInviteListView.as_view()),
    path("tour-invites/<uuid:plan_id>", MyTourInviteView.as_view()),
    path("tour-publications/<uuid:public_id>/report", TourPublicationReportView.as_view()),
    path("tour-publications/search", TourSearchView.as_view()),
    path("tour-runs/<uuid:run_id>", TourRunView.as_view()),
    path("tour-runs/<uuid:run_id>/me", TourRunMemberView.as_view()),
    path("tour-runs/<uuid:run_id>/preview", TourRunPreviewView.as_view()),
    path("tour-shares/<slug:token>", PublicTourView.as_view()),
    path("pubs/search", TourPubSearchView.as_view()),
    path("challenges", ChallengeListView.as_view(), name="challenges"),
    path("community-events", CommunityEventCollectionView.as_view(), name="community-events"),
    path(
        "community-events/discover",
        CommunityEventDiscoveryView.as_view(),
        name="community-events-discover",
    ),
    path(
        "community-events/<uuid:event_id>",
        CommunityEventDetailView.as_view(),
        name="community-event-detail",
    ),
    path(
        "community-events/<uuid:event_id>/join",
        CommunityEventJoinView.as_view(),
        name="community-event-join",
    ),
    path(
        "community-events/<uuid:event_id>/teams",
        CommunityEventTeamCollectionView.as_view(),
        name="community-event-teams",
    ),
    path(
        "community-events/<uuid:event_id>/teams/<uuid:team_id>",
        CommunityEventTeamDetailView.as_view(),
        name="community-event-team-detail",
    ),
    path(
        "community-events/<uuid:event_id>/teams/<uuid:team_id>/join",
        CommunityEventTeamMembershipView.as_view(),
        name="community-event-team-join",
    ),
    path(
        "community-events/<uuid:event_id>/requests/<uuid:request_id>/<str:action>",
        CommunityEventRequestDecisionView.as_view(),
        name="community-event-request-decision",
    ),
    path(
        "community-events/<uuid:event_id>/cancel",
        CommunityEventCancelView.as_view(),
        name="community-event-cancel",
    ),
    path(
        "community-events/<uuid:event_id>/report",
        CommunityEventReportView.as_view(),
        name="community-event-report",
    ),
    path("pub-events", PubEventView.as_view(), name="pub-events"),
    path("transit/stops", TransitStopsView.as_view(), name="transit-stops"),
    path("transit/last-direct", TransitLastDirectView.as_view(), name="transit-last-direct"),
    path("party-evenings", PartyEveningCollectionView.as_view(), name="party-evenings"),
    # Keep this literal route before the catch-all <code> detail route below.
    path(
        "party-evenings/history",
        PartyEveningHistoryView.as_view(),
        name="party-evening-history",
    ),
    path(
        "party-evenings/<str:code>/join",
        PartyEveningJoinView.as_view(),
        name="party-evening-join",
    ),
    path(
        "party-evenings/<str:code>/end",
        PartyEveningEndView.as_view(),
        name="party-evening-end",
    ),
    path(
        "party-evenings/<str:code>/drinks",
        PartyEveningDrinkView.as_view(),
        name="party-evening-drinks",
    ),
    # Games. Additive: released apps do not call these, and the evening detail
    # they DO call is unchanged.
    path(
        "party-evenings/<str:code>/games",
        PartyGameCollectionView.as_view(),
        name="party-evening-games",
    ),
    path(
        "party-evenings/<str:code>/games/stream",
        party_game_stream,
        name="party-evening-games-stream",
    ),
    path(
        "party-evenings/<str:code>/games/<str:game_id>/events",
        PartyGameEventView.as_view(),
        name="party-evening-game-events",
    ),
    path(
        "party-evenings/<str:code>/record",
        PartyEveningRecordView.as_view(),
        name="party-evening-record",
    ),
    path(
        "party-evenings/<str:code>",
        PartyEveningDetailView.as_view(),
        name="party-evening-detail",
    ),
    path("pub-hours", PubHoursView.as_view(), name="pub-hours"),
    path("pub-community", PubCommunityView.as_view(), name="pub-community"),
    path("pub-menu-scan", MenuScanView.as_view(), name="pub-menu-scan"),
    path("drinks", DrinksView.as_view(http_method_names=["get", "post", "options"]), name="drinks"),
    path(
        "drinks/<uuid:client_id>",
        DrinksView.as_view(http_method_names=["patch", "delete", "options"]),
        name="drinks-delete",
    ),
    path(
        "beer-checkins",
        BeerCheckInView.as_view(http_method_names=["get", "post", "options"]),
        name="beer-checkins",
    ),
    path("beer-checkins/feed", BeerCheckInFeedView.as_view(), name="beer-checkins-feed"),
    path(
        "beer-checkins/<uuid:client_id>",
        BeerCheckInView.as_view(http_method_names=["delete", "options"]),
        name="beer-checkins-delete",
    ),
    path(
        "beer-checkins/<uuid:checkin_id>/react",
        BeerCheckInReactView.as_view(),
        name="beer-checkins-react",
    ),
    path("nights", PublishedNightView.as_view(http_method_names=["post", "options"]), name="nights"),
    path("nights/feed", PublishedNightFeedView.as_view(), name="nights-feed"),
    path("nights/summary", NightsSummaryView.as_view(), name="nights-summary"),
    path(
        "nights/<uuid:night_id>/detail",
        PublishedNightDetailView.as_view(),
        name="night-detail",
    ),
    path(
        "nights/<uuid:night_id>/comments",
        PublishedNightCommentView.as_view(),
        name="night-comments",
    ),
    path(
        "nights/<uuid:night_id>/comments/<uuid:comment_id>",
        PublishedNightCommentDeleteView.as_view(),
        name="night-comment-delete",
    ),
    path(
        "nights/<uuid:night_id>/react",
        PublishedNightReactView.as_view(),
        name="nights-react",
    ),
    path(
        "nights/<str:client_id>",
        PublishedNightView.as_view(http_method_names=["delete", "options"]),
        name="nights-delete",
    ),
    path("beers/memory", BeerMemoryView.as_view(), name="beer-memory"),
    path("beers/detail", BeerDetailView.as_view(), name="beer-detail"),
    path("beers/nearby", BeersNearbyView.as_view(), name="beers-nearby"),
    path("beer-label-scan", BeerLabelScanView.as_view(), name="beer-label-scan"),
    path("beers/ranking", BeerRankingView.as_view(), name="beers-ranking"),
    path("beers/style", BeerStyleVoteView.as_view(), name="beers-style"),
    path("beers/search", BeerSearchView.as_view(), name="beers-search"),
    path("beers/reviews", BeerReviewsView.as_view(), name="beers-reviews"),
    path("beers/collection", BeerCollectionView.as_view(), name="beers-collection"),
    path("beers/photos", BeerPhotosView.as_view(), name="beer-photos-by-beer"),
    # --- photo diary + FotoPivař contest ---
    path(
        "beer-photos",
        BeerPhotoView.as_view(http_method_names=["get", "post", "options"]),
        name="beer-photos",
    ),
    path(
        "beer-photos/by-client/<uuid:client_id>",
        BeerPhotoView.as_view(http_method_names=["delete", "options"]),
        name="beer-photos-delete-by-client",
    ),
    path(
        "beer-photos/<uuid:photo_id>",
        BeerPhotoView.as_view(http_method_names=["delete", "options"]),
        name="beer-photos-delete",
    ),
    path(
        "friends/beer-photos/feed",
        FriendsBeerPhotosFeedView.as_view(),
        name="friends-beer-photos-feed",
    ),
    path("photo-contest", PhotoContestView.as_view(), name="photo-contest"),
    path(
        "photo-contest/entries",
        PhotoContestEntryView.as_view(),
        name="photo-contest-entries",
    ),
    path("photo-contest/vote", PhotoContestVoteView.as_view(), name="photo-contest-vote"),
    path(
        "photo-contest/entries/<uuid:entry_id>",
        PhotoContestEntryDetailView.as_view(),
        name="photo-contest-entry",
    ),
    path(
        "photo-contest/entries/<uuid:entry_id>/round",
        PhotoContestRoundView.as_view(),
        name="photo-contest-entry-round",
    ),
    path("beer-brands/suggest", BeerBrandSuggestView.as_view(), name="beer-brands-suggest"),
    path(
        "pub-ratings",
        PubRatingView.as_view(http_method_names=["get", "put", "options"]),
        name="pub-ratings",
    ),
    path(
        "pub-ratings/<str:cache_key>",
        PubRatingView.as_view(http_method_names=["delete", "options"]),
        name="pub-ratings-delete",
    ),
    path(
        "beer-watches",
        BeerWatchesView.as_view(http_method_names=["get", "post", "options"]),
        name="beer-watches",
    ),
    path(
        "beer-watches/settings",
        BeerWatchSettingsView.as_view(http_method_names=["patch", "options"]),
        name="beer-watches-settings",
    ),
    path(
        "beer-watches/<str:product_key>",
        BeerWatchDetailView.as_view(http_method_names=["delete", "options"]),
        name="beer-watches-delete",
    ),
    path(
        "pub-favorites",
        PubFavoriteView.as_view(http_method_names=["get", "put", "options"]),
        name="pub-favorites",
    ),
    path(
        "pub-favorites/<str:cache_key>",
        PubFavoriteView.as_view(http_method_names=["delete", "options"]),
        name="pub-favorites-delete",
    ),
    path(
        "pub-visited-marks",
        PubVisitedMarkView.as_view(http_method_names=["get", "put", "options"]),
        name="pub-visited-marks",
    ),
    path(
        "pub-visits",
        PubVisitView.as_view(http_method_names=["get", "post", "options"]),
        name="pub-visits",
    ),
    path(
        "pub-visits/<uuid:client_id>",
        PubVisitView.as_view(http_method_names=["delete", "options"]),
        name="pub-visits-delete",
    ),
    path("pub-amenities/kinds", PubAmenityKindsView.as_view(), name="pub-amenity-kinds"),
    path(
        "pub-amenities/votes",
        PubAmenityVoteView.as_view(http_method_names=["get", "put", "options"]),
        name="pub-amenity-votes",
    ),
    # Retraction is the null-value PUT above; this DELETE is an idempotent
    # convenience filtering only by (account, cache_key, amenity_key) with NO
    # AmenityKind existence check, so a vote for a since-deactivated kind can
    # always be cleared. Both segments are URL-encoded.
    path(
        "pub-amenities/votes/<str:cache_key>/<str:amenity_key>",
        PubAmenityVoteView.as_view(http_method_names=["delete", "options"]),
        name="pub-amenity-votes-delete",
    ),
    path("pub-amenities", PubAmenityReadView.as_view(), name="pub-amenities-read"),
    path(
        "pubs/<uuid:client_id>",
        UserAddedPubView.as_view(http_method_names=["patch", "delete", "options"]),
        name="user-added-pub-detail",
    ),
    path(
        "pubs",
        UserAddedPubView.as_view(http_method_names=["get", "post", "options"]),
        name="user-added-pubs",
    ),
    path("pubs/near", PubsNearView.as_view(), name="pubs-near"),
    path("pubs/ranking", PubRankingView.as_view(), name="pubs-ranking"),
    path(
        "pubs/beers-last-week",
        PubBeersLastWeekView.as_view(),
        name="pubs-beers-last-week",
    ),
    path("pubs/beer-board", PubBeerBoardView.as_view(), name="pubs-beer-board"),
    path("pubs/regulars", PubRegularsView.as_view(), name="pubs-regulars"),
    path("pubs/suggest", PubLocationSuggestView.as_view(), name="pubs-suggest"),
    path("pubs/geocode", PubLocationGeocodeView.as_view(), name="pubs-geocode"),
    path(
        "pubs/reverse-geocode",
        PubLocationReverseGeocodeView.as_view(),
        name="pubs-reverse-geocode",
    ),
    path("pub-name-corrections", PubNameCorrectionView.as_view(), name="pub-name-corrections"),
    path("pub-reports", PubReportView.as_view(), name="pub-reports"),
    path("pub-reports/blocked", BlockedPubReportsView.as_view(), name="pub-reports-blocked"),
    path("content-reports", ContentReportView.as_view(), name="content-reports"),
    path("feedback", FeedbackView.as_view(), name="feedback"),
    path("client-events", ClientEventsView.as_view(), name="client-events"),
    path("pub-reach", PubReachView.as_view(), name="pub-reach"),
    path("leaderboards", LeaderboardsView.as_view(), name="leaderboards"),
    path("push-device", PushDeviceView.as_view(), name="push-device"),
    path("friends", FriendsView.as_view(), name="friends"),
    path("follows", FollowView.as_view(), name="follows"),
    path("follows/<uuid:account_id>", FollowDetailView.as_view(), name="follow-delete"),
    path("friends/live", FriendsLiveView.as_view(), name="friends-live"),
    path("friends/drink-feed", FriendDrinkFeedView.as_view(), name="friends-drink-feed"),
    path("friends/search", FriendSearchView.as_view(), name="friends-search"),
    path("friends/table", FriendTableView.as_view(), name="friends-table"),
    path("friends/requests", FriendRequestView.as_view(), name="friends-requests"),
    path(
        "friends/requests/<uuid:request_id>/<str:action>",
        FriendRequestActionView.as_view(),
        name="friends-request-action",
    ),
    # Growth: my reusable invite code + resolve-a-code-to-inviter (claim screen).
    path("friends/invite", FriendInviteView.as_view(), name="friends-invite"),
    path(
        "friends/invite/<str:code>",
        FriendInviteResolveView.as_view(),
        name="friends-invite-resolve",
    ),
    # Safety: block (POST + GET list) / unblock (DELETE with account id).
    path(
        "friends/blocks",
        FriendBlockView.as_view(http_method_names=["get", "post", "options"]),
        name="friends-blocks",
    ),
    path(
        "friends/blocks/<uuid:account_id>",
        FriendBlockView.as_view(http_method_names=["delete", "options"]),
        name="friends-block-delete",
    ),
    # RSVP loop + reactions + social settings — placed ABOVE friends/<uuid:account_id>
    # so the static segments are never shadowed by the account-id catch-all.
    path(
        "friends/pub-activity/<uuid:activity_id>/respond",
        FriendActivityRespondView.as_view(),
        name="friends-activity-respond",
    ),
    path(
        "friends/pub-activity/<uuid:activity_id>/react",
        FriendActivityReactView.as_view(),
        name="friends-activity-react",
    ),
    path("friends/settings", FriendSettingsView.as_view(), name="friends-settings"),
    # New look: open invitations, host reminders, home evenings, direct pings.
    path("friends/plans", PartaPlansView.as_view(), name="friends-plans"),
    path(
        "friends/pub-activity/<uuid:activity_id>/remind",
        PartaPlanRemindView.as_view(),
        name="friends-activity-remind",
    ),
    path(
        "friends/pub-activity/<uuid:activity_id>/checkin",
        PartaHomeCheckinView.as_view(),
        name="friends-activity-checkin",
    ),
    path("friends/<uuid:account_id>/ping", FriendPingView.as_view(), name="friend-ping"),
    path("friends/<uuid:account_id>/cheer", FriendCheerView.as_view(), name="friend-cheer"),
    path(
        "friends/<uuid:public_id>/beer-photos",
        FriendBeerPhotosView.as_view(),
        name="friend-beer-photos",
    ),
    # Above friends/<uuid:account_id> so the duel suffix is not swallowed by it.
    path("friends/<uuid:account_id>/duel", FriendDuelView.as_view(), name="friend-duel"),
    path("friends/<uuid:account_id>", FriendDetailView.as_view(), name="friend-detail"),
    path(
        "friends/pub-activity",
        PartaActivityView.as_view(http_method_names=["post", "options"]),
        name="friends-pub-activity",
    ),
    path(
        "friends/pub-activity/<uuid:activity_id>",
        PartaActivityView.as_view(http_method_names=["get", "patch", "delete", "options"]),
        name="friends-pub-activity-end",
    ),
    path(
        "friends/notifications/read",
        FriendNotificationReadView.as_view(),
        name="friends-notifications-read",
    ),
    path("me/stats", MyStatsView.as_view(), name="me-stats"),
    path("me/wrapped/<int:year>", MyWrappedView.as_view(), name="me-wrapped"),
    path("release-notes", ReleaseNotesView.as_view(), name="release-notes"),
    path("health", HealthView.as_view(), name="health"),
    path("ops/live", OpsLiveView.as_view(), name="ops-live"),
    path("account", AccountView.as_view(), name="account"),
    path(
        "account/deletion-status",
        AccountDeletionStatusView.as_view(),
        name="account-deletion-status",
    ),
    path("account/me", AccountMeView.as_view(), name="account-me"),
    path(
        "account/me/ugc-consent",
        AccountUGCConsentView.as_view(),
        name="account-ugc-consent",
    ),
    path("account/me/avatar", AccountAvatarView.as_view(), name="account-me-avatar"),
    path("account/me/xp-events", AccountXpEventsView.as_view(), name="account-me-xp-events"),
    path(
        "account/me/badge-progress",
        AccountBadgeProgressView.as_view(),
        name="account-me-badge-progress",
    ),
    path(
        "account/me/night-summary",
        AccountNightSummaryView.as_view(),
        name="account-me-night-summary",
    ),
    path(
        "account/me/purchases/restore",
        RestorePurchasesView.as_view(),
        name="account-restore-purchases",
    ),
    path("account/export", AccountExportView.as_view(), name="account-export"),
    path(
        "account/nickname-available",
        NicknameAvailableView.as_view(),
        name="account-nickname-available",
    ),
    # --- user accounts / auth ---
    path("auth/register", RegisterView.as_view(), name="auth-register"),
    path("auth/login", LoginView.as_view(), name="auth-login"),
    path("auth/google", GoogleAuthView.as_view(), name="auth-google"),
    path("auth/apple", AppleAuthView.as_view(), name="auth-apple"),
    path("auth/link", LinkView.as_view(), name="auth-link"),
    path("auth/unlink", UnlinkView.as_view(), name="auth-unlink"),
    path("auth/set-password", SetPasswordView.as_view(), name="auth-set-password"),
    path("auth/logout", LogoutView.as_view(), name="auth-logout"),
    path(
        "auth/request-password-reset",
        RequestPasswordResetView.as_view(),
        name="auth-request-password-reset",
    ),
    path("auth/reset", ResetPasswordLandingView.as_view(), name="auth-reset-page"),
    path("auth/reset-password", ResetPasswordView.as_view(), name="auth-reset-password"),
    path(
        "auth/request-email-verify",
        RequestEmailVerificationView.as_view(),
        name="auth-request-email-verify",
    ),
    path("auth/verify-email", VerifyEmailView.as_view(), name="auth-verify-email"),
]
