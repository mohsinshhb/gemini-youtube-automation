import os
import re
import sys
import json
import datetime
import time
import traceback
from pathlib import Path
from moviepy.editor import VideoFileClip

from src.generator import (
    generate_lesson_content,
    text_to_speech,
    get_pixabay_video,
    create_video
)
from src.uploader import upload_to_youtube

CONTENT_PLAN_FILE = Path("content_plan.json")
OUTPUT_DIR = Path("output")
LESSONS_PER_RUN = 1

def extract_thumbnail(video_path, output_path):
    """Extracts a frame from the video to use as the YouTube thumbnail."""
    try:
        if os.path.exists(video_path) and os.path.getsize(video_path) > 0:
            with VideoFileClip(str(video_path)) as clip:
                # Grab a frame at 1.0s, or at 0.1s if video is shorter
                grab_time = 1.0 if clip.duration > 1.5 else 0.1
                clip.save_frame(str(output_path), t=grab_time)
            return output_path
    except Exception as e:
        print(f"⚠️ Could not extract thumbnail: {e}")
    return None

def get_content_plan():
    if not CONTENT_PLAN_FILE.exists():
        print("📄 content_plan.json not found. Creating a default plan...")
        new_plan = {
            "lessons": [
                {
                    "chapter": 1,
                    "part": 1,
                    "title": "My Custom Story",
                    "status": "pending",
                    "youtube_id": None
                }
            ]
        }
        with open(CONTENT_PLAN_FILE, 'w') as f: 
            json.dump(new_plan, f, indent=2)
        return new_plan
    else:
        with open(CONTENT_PLAN_FILE, 'r') as f: 
            return json.load(f)

def update_content_plan(plan):
    with open(CONTENT_PLAN_FILE, 'w') as f: 
        json.dump(plan, f, indent=2)

def produce_lesson_videos(lesson):
    print(f"\n▶️ Starting production for: '{lesson['title']}'")
    
    date_str = datetime.datetime.now().strftime('%Y%m%d')
    chapter_str = re.sub(r'[^\w]', '_', str(lesson['chapter'])).strip('_')
    unique_id = f"{date_str}_{chapter_str}"
    
    # 1. Read script and generate AI Metadata
    lesson_content = generate_lesson_content(lesson['title'])
    
    # 2. Generate Audio
    print("\n--- Producing Audio ---")
    all_slides = lesson_content['long_form_slides']
    slide_scripts = [s['content'] for s in all_slides]
    slide_audio_paths = []
    for i, script in enumerate(slide_scripts):
        wav_path = text_to_speech(script, OUTPUT_DIR / f"audio_{i}_{unique_id}.mp3")
        slide_audio_paths.append(wav_path)

    # 3. Download Moving Video Backgrounds (Pixabay)
    print("\n--- Downloading Video Backgrounds ---")
    video_paths = [get_pixabay_video(s['title'], 'long') for s in all_slides]

    # 4. Create Long Video with Captions
    print("\n--- Creating Long Video ---")
    long_video_path = OUTPUT_DIR / f"long_{unique_id}.mp4"
    create_video(video_paths, slide_audio_paths, long_video_path, 'long', slide_scripts)
    
    # Extract a thumbnail from the generated video
    long_thumb_path = extract_thumbnail(long_video_path, OUTPUT_DIR / f"thumb_long_{unique_id}.png")

    # 5. Create Short Video with Captions
    print("\n--- Producing Short Video ---")
    short_script = f"{lesson_content['short_form_highlight']}\n\nLink in description!"
    short_audio_path = text_to_speech(short_script, OUTPUT_DIR / f"short_audio_{unique_id}.mp3")
    
    # Download a vertical background for the short
    short_video_paths = [get_pixabay_video("story background", 'short')]
    short_video_path = OUTPUT_DIR / f"short_{unique_id}.mp4"
    create_video(short_video_paths, [short_audio_path], short_video_path, 'short', [short_script])
    
    short_thumb_path = extract_thumbnail(short_video_path, OUTPUT_DIR / f"thumb_short_{unique_id}.png")

    # 6. Upload to YouTube
    print("\n📤 Uploading to YouTube...")
    ai_title = lesson_content['video_title']
    
    # 👈 FIX: Ensure hashtags are a string before processing
    raw_tags = lesson_content.get('hashtags', "#Story #Funny")
    if isinstance(raw_tags, list):
        raw_tags = " ".join(raw_tags)
    
    ai_desc = f"{lesson_content['description']}\n\n{raw_tags}"
    ai_tags = str(raw_tags).replace("#", "").replace(" ", ",") + ",story,funny"

    long_video_id = upload_to_youtube(long_video_path, ai_title, ai_desc, ai_tags, long_thumb_path)

    if long_video_id:
        print("⏳ Waiting 30 seconds before uploading the short...")
        time.sleep(30)
        short_title = f"{ai_title} #Shorts"
        short_desc = f"{lesson_content['description']}\n\nWatch the full story: https://www.youtube.com/watch?v={long_video_id}\n\n{raw_tags}"
        
        upload_to_youtube(short_video_path, short_title.strip(), short_desc, ai_tags, short_thumb_path)
        return long_video_id
    else:
        print("❌ ERROR: Long video upload failed. Skipping Short upload.")
        return None

def main():
    print("🚀 Starting Story Generator")
    try:
        OUTPUT_DIR.mkdir(exist_ok=True)
        plan = get_content_plan()
        pending = [(i, lesson) for i, lesson in enumerate(plan['lessons']) if lesson['status'] == 'pending']

        if not pending:
            print("🎉 All stories produced! Resetting plan...")
            plan['lessons'][0]['status'] = 'pending'
            update_content_plan(plan)
            pending = [(0, plan['lessons'][0])]

        for lesson_index, lesson in pending[:LESSONS_PER_RUN]:
            try:
                video_id = produce_lesson_videos(lesson)
                if video_id:
                    for original_lesson in plan['lessons']:
                        if original_lesson['title'].strip().lower() == lesson['title'].strip().lower():
                            original_lesson['status'] = 'complete'
                            original_lesson['youtube_id'] = video_id
                            break
            except Exception as e:
                print(f"❌ ERROR during video production: {e}")
                traceback.print_exc()
            finally:
                update_content_plan(plan)
                print("📦 Content plan saved.")

    except Exception as e:
        traceback.print_exc()
        sys.exit(1)

    # Cleanup temp files
    for file in OUTPUT_DIR.glob("*.wav"):
        file.unlink()
    for file in OUTPUT_DIR.glob("temp_video_*.mp4"):
        file.unlink()

if __name__ == "__main__":
    main()
