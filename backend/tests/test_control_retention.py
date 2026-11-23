"""Read-only retention proposal and rotation attention boundaries."""
from copy import deepcopy
import unittest

from backend.app import control_retention as retention,control_journal as journal,backup_controls as controls
from backend.app.backup_archive import BackupError


class RetentionTests(unittest.TestCase):
    def test_effective_rule_requires_exact_proposal_and_rejects_shorter_overlap(self):
        rules=[{'fileNamePrefix':'archives/','daysFromUploadingToHiding':1,'daysFromHidingToDeleting':1},
               deepcopy(retention.PROPOSED_RULE)]
        before=deepcopy(rules);result=retention.validate_proposed_lifecycle(rules)
        self.assertTrue(result['configuration_matches_proposal']);self.assertFalse(result['activation_authorized'])
        self.assertFalse(result['physical_expiry_verified']);self.assertEqual(rules,before)
        for extra in ({'fileNamePrefix':'','daysFromUploadingToHiding':1},
                      {'fileNamePrefix':'controls/probe','daysFromUploadingToHiding':1},
                      {'fileNamePrefix':'controls/','daysFromHidingToDeleting':True}):
            with self.subTest(extra=extra),self.assertRaises(BackupError):retention.validate_proposed_lifecycle([*rules,extra])
        with self.assertRaises(BackupError):retention.validate_proposed_lifecycle([])

    def test_age_threshold_and_request_estimate_do_not_claim_expiry_or_schedule(self):
        stamp=1_795_000_000;key=b'k'*32;source='fictional-retention'
        checkpoint=controls.seal_controls([],[],key,source,clock=stamp)
        log=[journal.baseline(checkpoint,key,source,clock=stamp)];root=journal.fingerprint(log[0])
        early=retention.assess_rotation(log,key,source,root,clock=stamp+retention.ROTATION_WARNING_SECONDS-1)
        due=retention.assess_rotation(log,key,source,root,clock=stamp+retention.ROTATION_WARNING_SECONDS)
        self.assertFalse(early['rotation_attention_required']);self.assertEqual(due['attention_reasons'],['baseline_age'])
        self.assertEqual(due['inspection_http_requests_minimum'],3)
        for field in ('scheduled_rotation_enabled','physical_expiry_verified','deletion_requested','offline_restore_authorized'):
            self.assertFalse(due[field])
        with self.assertRaises(BackupError):retention.assess_rotation(log,key,source,root,listed_versions=True,clock=stamp)


if __name__=='__main__':unittest.main()
