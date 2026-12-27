IG_TIME = {"ig_reels_avg_watch_time":"API average (ms)", "ig_reels_video_view_total_time":"API total (ms)"}

# Separate counters. No subtraction across surfaces, periods or publishers.
SUPPLEMENT={"facebook_views":"Facebook distribution of IG media","total_views":"IG total views (all surfaces)","total_comments":"IG total comments (all surfaces)",
            "total_likes":"IG total likes (all surfaces)","reels_skip_rate":"IG native skip rate",
            "follows":"IG API follows","profile_visits":"IG profile visits","reposts":"IG reposts"}

def candidates(kind):
    if kind=="reel":
        return tuple(k for k in SUPPLEMENT if k not in ("profile_visits","follows"))
    return tuple(k for k in SUPPLEMENT if k!="reels_skip_rate" and (k!="facebook_views" or kind=="carousel"))


FB_EXTRA={"blue_reels_play_count":"Initial Reel plays","fb_reels_replay_count":"Replays",
          "post_video_followers":"Reel follows","total_video_views":"Video 3s views",
          "total_video_views_unique":"Video 3s viewers","total_video_views_organic":"Organic video 3s views",
          "total_video_views_paid":"Paid video 3s views","total_video_60s_excludes_shorter_views":"Video 60s views",
          "total_video_view_total_time":"Video total (ms)","total_video_avg_time_watched":"Video average (ms)"}
AUDIENCE={"follower_views":"Follower views","non_follower_views":"Non-follower views"}
