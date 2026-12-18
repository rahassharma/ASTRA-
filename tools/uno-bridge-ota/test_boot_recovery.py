"""Model important ESP-IDF/Arduino boot-record cases; not a bootloader emulator.

The purpose is to disprove assumptions about rollback, not to authorize writes.
The compiled bootloader and hardware have not been exercised by these tests.
"""
import unittest

NEW, PENDING, VALID, INVALID, ABORTED, UNDEFINED = 0, 1, 2, 3, 4, 0xffffffff

def pick(records):
    valid = [(seq, slot, state) for seq, slot, state in records
             if seq and seq != 0xffffffff and state not in (INVALID, ABORTED)]
    return max(valid) if valid else None

def early_arduino_init(record):
    seq, slot, state = record
    # Arduino core weak defaults: verifyOta() true, verifyRollbackLater() false.
    return seq, slot, VALID if state == PENDING else state

class RecoveryRisk(unittest.TestCase):
    def test_failed_unvalidated_boot_can_fall_back_in_model(self):
        old = (1, 0, UNDEFINED)
        candidate = (2, 1, ABORTED)
        self.assertEqual(pick([old, candidate]), old)
    def test_early_auto_confirmation_does_not_require_cloud_success(self):
        old = (1, 0, UNDEFINED)
        candidate = early_arduino_init((2, 1, PENDING))
        self.assertEqual(candidate, (2, 1, VALID))
        # A later Cloud/Wi-Fi failure alone does not change the selected record.
        self.assertEqual(pick([old, candidate]), candidate)
    def test_without_verified_bootloader_no_rollback_claim(self):
        # If rollback support is absent, the image may boot as UNDEFINED.
        # A later functional failure likewise has no automatic fallback here.
        self.assertEqual(pick([(1, 0, UNDEFINED), (2, 1, UNDEFINED)])[1], 1)

if __name__ == '__main__': unittest.main()
