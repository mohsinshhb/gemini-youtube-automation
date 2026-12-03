# FILE: src/generator.py
# FINAL, CLEAN VERSION: Custom Script-to-Video with Edge-TTS natural male voice.

import os
import json
import time
import random
import requests
import asyncio
import edge_tts
from io import BytesIO
from google import genai
from moviepy.editor import AudioFileClip, ImageClip, CompositeAudioClip, concatenate_videoclips, vfx
from moviepy.config import change_settings
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pathlib import Path
from pydub import AudioSegment

# --- Configuration ---
ASSETS_PATH = Path("assets")
FONT_FILE = ASSETS_PATH / "fonts/arial.ttf"
BACKGROUND_MUSIC_PATH = ASSETS_PATH / "music/bg_music.mp3"
FALLBACK_THUMBNAIL_FONT = ImageFont.load_default()
YOUR_NAME = "Chaitanya"

# GitHub Actions compatibility for ImageMagick
if os.name == 'posix':
    change_settings({"IMAGEMAGICK_BINARY": "/usr/bin/convert"})


def get_pexels_image(query, video_type):
    """Searches for a relevant image on Pixabay and returns the image object."""
    pixabay_api_key = os.getenv("PIXABAY_API_KEY")
    if not pixabay_api_key:
        print("⚠️ PIXABAY_API_KEY not found. Using solid color background.")
        return None

    orientation = 'horizontal' if video_type == 'long' else 'vertical'
    
    # 👈 FIX: Try the exact title, then a shorter version, then fallback to "story" so it NEVER goes black
    search_terms = [query, " ".join(query.split()[:2]), "story", "funny", "abstract"]

    for term in search_terms:
        if not term.strip(): continue
        try:
            params = {
                "key": pixabay_api_key,
                "q": term,
                "image_type": "photo",
                "orientation": orientation,
                "per_page": 1,
                "safesearch": "true"
            }
            response = requests.get("https://pixabay.com/api/", params=params, timeout=10)
            data = response.json()
            
            if data.get('hits') and len(data['hits']) > 0:
                image_url = data['hits'][0]['largeImageURL']
                image_response = requests.get(image_url, timeout=10)
                return Image.open(BytesIO(image_response.content)).convert("RGBA")
        except Exception:
            pass # Move to the next search term if it fails
            
    return None


def text_to_speech(text, output_path):
    """Converts text to speech using edge-tts with robust retry logic and a fallback voice."""
    print(f"🎤 Converting script to a natural male voice...")
    temp_mp3_path = str(output_path).replace('.mp3', '_temp.mp3')
    wav_path = str(output_path.with_suffix('.wav'))
    
    # 👇 Primary and Fallback voices
    primary_voice = "en-US-AndrewNeural" 
    fallback_voice = "en-US-GuyNeural" 

    async def _generate_audio(voice_name):
        communicate = edge_tts.Communicate(text, voice_name)
        await communicate.save(temp_mp3_path)

    # 👈 Retry Loop (Tries up to 5 times with exponential backoff)
    for attempt in range(5):
        try:
            # Try primary voice first
            asyncio.run(_generate_audio(primary_voice))
            break # If successful, break out of the loop
            
        except Exception as e:
            print(f"⚠️ TTS Attempt {attempt + 1} failed with primary voice: {e}")
            
            # If primary fails on the last try, switch to fallback voice
            if attempt == 4:
                print(f"🔄 Switching to fallback voice: {fallback_voice}")
                try:
                    asyncio.run(_generate_audio(fallback_voice))
                    break
                except Exception as e2:
                    print(f"❌ Fallback voice also failed: {e2}")
                    raise e2
            
            # Wait a bit before trying again (exponential backoff)
            wait_time = (2 ** attempt) + (random.uniform(0, 1))
            print(f"⏳ Waiting {wait_time:.1f}s before retrying...")
            time.sleep(wait_time)

    try:
        # Convert to WAV for MoviePy compatibility
        audio = AudioSegment.from_mp3(temp_mp3_path)
        audio.export(wav_path, format="wav", codec="pcm_s16le")
        os.remove(temp_mp3_path)
        print(f"✅ Speech generated successfully!")
        return Path(wav_path)
    except Exception as e:
        print(f"❌ ERROR: Failed to process audio file: {e}")
        if os.path.exists(temp_mp3_path): 
            os.remove(temp_mp3_path)
        raise


def generate_curriculum(previous_titles=None):
    """Generates the entire course curriculum using Gemini. (Kept for backwards compatibility)"""
    print("🤖 No content plan found. Generating a new curriculum from scratch...")
    try:
        client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])

        history = ""
        if previous_titles:
            formatted = "\n".join([f"{i+1}. {t}" for i, t in enumerate(previous_titles)])
            history = f"The following lessons have already been created:\n{formatted}\n\nPlease continue from where this series left off.\n"

        prompt = f"""
        You are an expert AI educator. Generate a curriculum for a YouTube series called 'AI for Developers by {YOUR_NAME}'.
        {history}
        The style must be: 'Assume the viewer is a beginner or non-technical person starting their journey into AI as a developer.
        Use simple real-world analogies, relatable examples, and then connect to technical concepts.'

        Respond with ONLY a valid JSON object. The object must contain a key "lessons" which is a list of 20 lesson objects.
        Each lesson object must have these keys: "chapter", "part", "title", "status" (defaulted to "pending"), and "youtube_id" (defaulted to null).
        """
        response = client.models.generate_content(model='gemini-4-hydrogen', contents=prompt)
        json_string = response.text.strip().replace("```json", "").replace("```", "")
        curriculum = json.loads(json_string)
        print("✅ New curriculum generated successfully!")
        return curriculum
    except Exception as e:
        print(f"❌ CRITICAL ERROR: Failed to generate curriculum. {e}")
        raise


def generate_lesson_content(lesson_title):
    """Reads custom script from my_script.txt and formats it for the video pipeline."""
    print(f"📖 Reading custom script from my_script.txt for: '{lesson_title}'...")
    try:
        script_file = Path("my_script.txt")
        if not script_file.exists():
            raise FileNotFoundError("my_script.txt not found. Please create it in the main repository folder.")

        with open(script_file, "r", encoding="utf-8") as f:
            raw_text = f.read().strip()

        # Split into slides by double line breaks
        blocks = [b.strip() for b in raw_text.split("\n\n") if b.strip()]
        
        slides = []
        for block in blocks:
            lines = block.split("\n")
            title = lines[0].strip()
            content = " ".join([l.strip() for l in lines[1:]]) if len(lines) > 1 else " " 
            slides.append({"title": title, "content": content})

        # Create a short form highlight (using the first slide's content)
        short_highlight = slides[0]["content"][:200] + "..." if slides else "Check out the full video!"

        print("✅ Custom script loaded successfully.")
        return {
            "long_form_slides": slides,
            "short_form_highlight": short_highlight,
            "hashtags": "#Story #Funny #Viral"
        }
    except Exception as e:
        print(f"❌ ERROR: Failed to read script: {e}")
        raise


def generate_visuals(output_dir, video_type, slide_content=None, thumbnail_title=None, slide_number=0, total_slides=0):
    """Generates a single professional slide with corrected alignment."""
    output_dir.mkdir(exist_ok=True, parents=True)
    is_thumbnail = thumbnail_title is not None

    width, height = (1920, 1080) if video_type == 'long' else (1080, 1920)
    title = thumbnail_title if is_thumbnail else slide_content.get("title", "")
    bg_image = get_pexels_image(title, video_type)

    if not bg_image:
        bg_image = Image.new('RGBA', (width, height), color=(12, 17, 29))
    bg_image = bg_image.resize((width, height)).filter(ImageFilter.GaussianBlur(5))
    darken_layer = Image.new('RGBA', bg_image.size, (0, 0, 0, 150))
    final_bg = Image.alpha_composite(bg_image, darken_layer).convert("RGB")

    if is_thumbnail and video_type == 'long':
        w, h = final_bg.size
        if h > w:
            print("⚠️ Detected vertical thumbnail for long video. Rotating and resizing to 1920x1080...")
            final_bg = final_bg.transpose(Image.ROTATE_270).resize((1920, 1080))

    draw = ImageDraw.Draw(final_bg)

    try:
        title_font = ImageFont.truetype(str(FONT_FILE), 80 if video_type == 'long' else 90)
        content_font = ImageFont.truetype(str(FONT_FILE), 45 if video_type == 'long' else 55)
    except IOError:
        title_font = content_font = FALLBACK_THUMBNAIL_FONT

    if not is_thumbnail:
        header_height = int(height * 0.18)
        draw.rectangle([0, 0, width, header_height], fill=(25, 40, 65, 200))

        words = title.split()
        title_lines = []
        current_line = ""
        for word in words:
            test_line = f"{current_line} {word}".strip()
            bbox = draw.textbbox((0, 0), test_line, font=title_font)
            if bbox[2] - bbox[0] < width * 0.9:
                current_line = test_line
            else:
                title_lines.append(current_line)
                current_line = word
        title_lines.append(current_line)

        line_height = title_font.getbbox("A")[3] + 10
        total_title_height = len(title_lines) * line_height
        y_text = (header_height - total_title_height) / 2

        for line in title_lines:
            bbox = draw.textbbox((0, 0), line, font=title_font)
            x = (width - (bbox[2] - bbox[0])) / 2
            draw.text((x, y_text), line, font=title_font, fill=(255, 255, 255))
            y_text += line_height
    else:
        bbox = draw.textbbox((0, 0), title, font=title_font)
        x = (width - (bbox[2] - bbox[0])) / 2
        y = (height - (bbox[3] - bbox[1])) / 2
        draw.text((x, y), title, font=title_font, fill=(255, 255, 255), stroke_width=2, stroke_fill="black")

    if not is_thumbnail:
        content = slide_content.get("content", "")
        is_special_slide = len(content.split()) < 10

        words = content.split()
        lines = []
        current_line = ""
        for word in words:
            test_line = f"{current_line} {word}".strip()
            if draw.textbbox((0, 0), test_line, font=content_font)[2] < width * 0.85:
                current_line = test_line
            else:
                lines.append(current_line)
                current_line = word
        lines.append(current_line)

        line_height = content_font.getbbox("A")[3] + 15
        total_text_height = len(lines) * line_height
        y_text = (height - total_text_height) / 2 if is_special_slide else header_height + 100

        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=content_font)
            x = (width - (bbox[2] - bbox[0])) / 2
            draw.text((x, y_text), line, font=content_font, fill=(230, 230, 230))
            y_text += line_height

        # 👈 Footer text removed

    file_prefix = "thumbnail" if is_thumbnail else f"slide_{slide_number:02d}"
    path = output_dir / f"{file_prefix}.png"
    final_bg.save(path)
    return str(path)


def create_video(slide_paths, audio_paths, output_path, video_type):
    """Creates a final video from slides and per-slide audio clips with optional background music."""
    print(f"🎬 Creating {video_type} video...")
    try:
        if not slide_paths or not audio_paths or len(slide_paths) != len(audio_paths):
            raise ValueError("Mismatch between slides and audio clips, or no slides provided.")

        image_clips = []
        for i, (img_path, audio_path) in enumerate(zip(slide_paths, audio_paths)):
            audio_clip = AudioFileClip(str(audio_path))
            duration = audio_clip.duration + 0.5
            
            # 👈 Ken Burns zoom effect
            img_clip = (
                ImageClip(img_path)
                .resize(lambda t: 1 + 0.05 * t)  
                .set_position(('center', 'center')) 
                .set_duration(duration)
                .set_audio(audio_clip)
                .fadein(0.5)
                .fadeout(0.5)
            )
            image_clips.append(img_clip)

        final_video = concatenate_videoclips(image_clips, method="compose")

        if BACKGROUND_MUSIC_PATH.exists():
            print("🎵 Adding background music...")
            bg_music = AudioFileClip(str(BACKGROUND_MUSIC_PATH)).volumex(0.05)
            if bg_music.duration < final_video.duration:
                bg_music = bg_music.fx(vfx.loop, duration=final_video.duration)
            else:
                bg_music = bg_music.subclip(0, final_video.duration)

            composite_audio = CompositeAudioClip([
                final_video.audio.volumex(1.2),
                bg_music
            ])
            final_video = final_video.set_audio(composite_audio)

        final_video.write_videofile(
            str(output_path),
            fps=24,
            codec="libx264",
            audio_codec="aac",
            audio_bitrate="192k",
            preset="medium",
            threads=4
        )
        print(f"✅ {video_type.capitalize()} video created successfully!")

    except Exception as e:
        print(f"❌ ERROR during video creation: {e}")
        raise
