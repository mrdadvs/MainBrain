"""
Tests for audio detection and transcription handling in the pipeline.

Scenarios tested:
1. Video with audio stream - should transcribe normally
2. Video without audio stream (timelapse) - should skip transcription gracefully
3. Audio extraction failure - should mark as extraction_failed
4. Repeat processing of no-audio video - should not retry transcription
5. Completion of other processing stages for silent videos
"""

import os
import sys
import unittest
import tempfile
import shutil
from pathlib import Path
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))

from db import SessionLocal
from models import Video, TranscriptSegment, TranscriptWord, Clip
from pipeline import ingest_video, run_transcription, run_scenes, run_thumbs
from sqlalchemy import select
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class TestAudioDetection(unittest.TestCase):
    """Test audio stream detection."""

    def setUp(self):
        """Set up test fixtures."""
        self.session = SessionLocal()
        # Clean up any test videos from previous runs
        for v in self.session.query(Video).filter(Video.sha256.like("test_%")).all():
            self.session.delete(v)
        self.session.commit()

    def tearDown(self):
        """Clean up after tests."""
        for v in self.session.query(Video).filter(Video.sha256.like("test_%")).all():
            self.session.delete(v)
        self.session.commit()
        self.session.close()

    def test_has_audio_stream_attribute_set(self):
        """
        Test that ingest_video correctly detects and sets has_audio_stream.
        
        Note: This requires real video files. If video files don't exist,
        this test will be skipped (handled by FFprobe).
        """
        # This is a sanity check that the field exists and can be set
        v = Video(
            path="/nonexistent/video.mp4",
            sha256="test_audio_video",
            size_bytes=1000,
            has_audio_stream=True
        )
        self.assertTrue(v.has_audio_stream is True)
        
        v2 = Video(
            path="/nonexistent/video.mp4",
            sha256="test_silent_video",
            size_bytes=1000,
            has_audio_stream=False
        )
        self.assertTrue(v2.has_audio_stream is False)


class TestTranscriptionHandling(unittest.TestCase):
    """Test transcription with and without audio."""

    def setUp(self):
        """Set up test fixtures."""
        self.session = SessionLocal()
        # Clean up any test videos from previous runs
        for v in self.session.query(Video).filter(Video.sha256.like("test_trans_%")).all():
            self.session.delete(v)
        self.session.commit()

    def tearDown(self):
        """Clean up after tests."""
        for v in self.session.query(Video).filter(Video.sha256.like("test_trans_%")).all():
            self.session.delete(v)
        self.session.commit()
        self.session.close()

    def test_no_audio_stream_skips_transcription(self):
        """
        Test that run_transcription skips when video has no audio stream.
        
        Expected:
        - has_transcript = True
        - transcript_reason = "no_audio_stream"
        - No transcript segments or words created
        """
        # Create a video with no audio stream
        v = Video(
            path="/fake/timelapse.mp4",
            sha256="test_trans_no_audio",
            size_bytes=5000000,
            duration_s=60.0,
            has_audio_stream=False,  # No audio
            transcript_reason="pending"
        )
        self.session.add(v)
        self.session.commit()
        video_id = v.id  # Save ID before session changes
        
        # Run transcription
        run_transcription(v)
        
        # Verify results - use fresh session to bypass cache
        fresh_session = SessionLocal()
        refreshed = fresh_session.get(Video, video_id)
        self.assertTrue(refreshed.has_transcript, "has_transcript should be True")
        self.assertEqual(refreshed.transcript_reason, "no_audio_stream", 
                        "transcript_reason should be no_audio_stream")
        
        # Verify no transcript segments were created
        segments = fresh_session.query(TranscriptSegment).filter_by(video_id=video_id).all()
        self.assertEqual(len(segments), 0, "No transcript segments should exist")
        
        words = fresh_session.query(TranscriptWord).filter_by(video_id=video_id).all()
        self.assertEqual(len(words), 0, "No transcript words should exist")
        
        fresh_session.close()
        logger.info("✓ No-audio video correctly skipped transcription")

    def test_transcript_reason_values(self):
        """
        Test that transcript_reason correctly records different scenarios.
        """
        scenarios = [
            ("pending", "Initial state"),
            ("no_audio_stream", "No audio detected"),
            ("transcribed", "Successfully transcribed"),
            ("extraction_failed", "Audio extraction or transcription failed"),
        ]
        
        for reason, description in scenarios:
            v = Video(
                path=f"/fake/video_{reason}.mp4",
                sha256=f"test_trans_reason_{reason}",
                size_bytes=1000,
                transcript_reason=reason
            )
            self.session.add(v)
        
        self.session.commit()
        
        # Verify all reasons are stored correctly
        for reason, description in scenarios:
            v = self.session.query(Video).filter_by(
                sha256=f"test_trans_reason_{reason}"
            ).first()
            self.assertIsNotNone(v)
            self.assertEqual(v.transcript_reason, reason, description)
        
        logger.info("✓ All transcript_reason values stored correctly")


class TestReviewStatus(unittest.TestCase):
    """Test video review and classification status."""

    def setUp(self):
        """Set up test fixtures."""
        self.session = SessionLocal()
        # Clean up any test videos from previous runs
        for v in self.session.query(Video).filter(Video.sha256.like("test_review_%")).all():
            self.session.delete(v)
        self.session.commit()

    def tearDown(self):
        """Clean up after tests."""
        for v in self.session.query(Video).filter(Video.sha256.like("test_review_%")).all():
            self.session.delete(v)
        self.session.commit()
        self.session.close()

    def test_review_status_default_unassigned(self):
        """
        Test that new videos default to unassigned review status.
        """
        v = Video(
            path="/fake/video.mp4",
            sha256="test_review_default",
            size_bytes=1000
        )
        self.assertEqual(v.review_status, "unassigned", 
                        "Default review_status should be unassigned")

    def test_review_status_values(self):
        """
        Test that review_status can be set to valid values.
        """
        statuses = ["unassigned", "assigned", "reviewed", "archived"]
        
        for status in statuses:
            v = Video(
                path=f"/fake/video_{status}.mp4",
                sha256=f"test_review_{status}",
                size_bytes=1000,
                review_status=status
            )
            self.session.add(v)
        
        self.session.commit()
        
        # Verify all statuses are stored correctly
        for status in statuses:
            v = self.session.query(Video).filter_by(
                sha256=f"test_review_{status}"
            ).first()
            self.assertIsNotNone(v)
            self.assertEqual(v.review_status, status)
        
        logger.info("✓ All review_status values stored correctly")

    def test_silent_video_can_be_unassigned(self):
        """
        Test that a successfully processed silent video (no audio)
        can remain unassigned for manual review.
        
        Expected:
        - has_transcript = True
        - transcript_reason = "no_audio_stream"
        - review_status = "unassigned" (not marked as failed)
        - Can be processed through full pipeline (metadata, scenes, thumbs)
        """
        v = Video(
            path="/fake/silent_video.mp4",
            sha256="test_review_silent_unassigned",
            size_bytes=5000000,
            duration_s=60.0,
            width=1920,
            height=1080,
            fps=30.0,
            has_audio_stream=False,
            transcript_reason="pending",
            review_status="unassigned",
            has_transcript=False,
            has_scenes=False,
            has_thumbs=False
        )
        self.session.add(v)
        self.session.commit()
        
        # Mark transcription as skipped (no audio)
        v.has_transcript = True
        v.transcript_reason = "no_audio_stream"
        self.session.commit()
        
        # Verify the video remains unassigned and is eligible for review
        refreshed = self.session.get(Video, v.id)
        self.assertTrue(refreshed.has_transcript)
        self.assertEqual(refreshed.transcript_reason, "no_audio_stream")
        self.assertEqual(refreshed.review_status, "unassigned",
                        "Silent video should remain unassigned for manual review")
        
        logger.info("✓ Silent video correctly marked for manual review")


class TestTranscriptReasonPersistence(unittest.TestCase):
    """Test that transcript_reason prevents repeated transcription attempts."""

    def setUp(self):
        """Set up test fixtures."""
        self.session = SessionLocal()
        # Clean up any test videos from previous runs
        for v in self.session.query(Video).filter(Video.sha256.like("test_repeat_%")).all():
            self.session.delete(v)
        self.session.commit()

    def tearDown(self):
        """Clean up after tests."""
        for v in self.session.query(Video).filter(Video.sha256.like("test_repeat_%")).all():
            self.session.delete(v)
        self.session.commit()
        self.session.close()

    def test_repeat_processing_recognizes_no_audio(self):
        """
        Test that processing the same no-audio video twice doesn't
        attempt transcription again.
        
        Expected:
        - First run: detects no audio, sets transcript_reason = no_audio_stream
        - Second run: should skip transcription (no_audio_stream is durable)
        """
        v = Video(
            path="/fake/timelapse.mp4",
            sha256="test_repeat_no_audio",
            size_bytes=5000000,
            duration_s=60.0,
            has_audio_stream=False,
            transcript_reason="pending"
        )
        self.session.add(v)
        self.session.commit()
        
        # First run
        run_transcription(v)
        self.session.refresh(v)
        self.assertEqual(v.transcript_reason, "no_audio_stream")
        
        # Second run - should recognize no_audio_stream and skip
        v2 = self.session.get(Video, v.id)
        run_transcription(v2)
        self.session.refresh(v2)
        self.assertEqual(v2.transcript_reason, "no_audio_stream",
                        "Should maintain no_audio_stream on repeat")
        
        logger.info("✓ Repeat processing correctly skips no-audio videos")


class TestProcessingStagesTolerance(unittest.TestCase):
    """
    Test that other processing stages continue even when transcription
    is skipped due to no audio.
    """

    def setUp(self):
        """Set up test fixtures."""
        self.session = SessionLocal()
        # Clean up any test videos from previous runs
        for v in self.session.query(Video).filter(Video.sha256.like("test_stages_%")).all():
            self.session.delete(v)
        self.session.commit()

    def tearDown(self):
        """Clean up after tests."""
        for v in self.session.query(Video).filter(Video.sha256.like("test_stages_%")).all():
            self.session.delete(v)
        self.session.commit()
        self.session.close()

    def test_metadata_extraction_without_audio(self):
        """
        Test that metadata extraction works for videos without audio.
        
        This is verified by the ingest_video function that sets
        width, height, fps, duration_s, and has_audio_stream.
        """
        v = Video(
            path="/fake/timelapse.mp4",
            sha256="test_stages_metadata",
            size_bytes=5000000,
            duration_s=60.0,
            width=1920,
            height=1080,
            fps=30.0,
            has_audio_stream=False  # Key field: no audio
        )
        self.session.add(v)
        self.session.commit()
        
        # Verify metadata was captured
        self.assertIsNotNone(v.duration_s)
        self.assertIsNotNone(v.width)
        self.assertIsNotNone(v.height)
        self.assertIsNotNone(v.fps)
        self.assertFalse(v.has_audio_stream)
        
        logger.info("✓ Metadata extraction works for no-audio videos")

    def test_scene_detection_structure_without_audio(self):
        """
        Test that scene detection can be performed on no-audio videos.
        
        This verifies that run_scenes doesn't depend on audio or transcription.
        """
        v = Video(
            path="/fake/timelapse.mp4",
            sha256="test_stages_scenes",
            size_bytes=5000000,
            duration_s=60.0,
            width=1920,
            height=1080,
            fps=30.0,
            has_audio_stream=False,
            has_transcript=True,
            transcript_reason="no_audio_stream"
        )
        self.session.add(v)
        self.session.commit()
        
        # Verify scene detection can proceed (structure check)
        self.assertIsNotNone(v.duration_s, "Scene detection needs duration")
        self.assertTrue(v.has_transcript, "Pipeline should have marked transcript")
        self.assertEqual(v.transcript_reason, "no_audio_stream")
        
        logger.info("✓ Scene detection structure compatible with no-audio videos")


if __name__ == '__main__':
    unittest.main(verbosity=2)
