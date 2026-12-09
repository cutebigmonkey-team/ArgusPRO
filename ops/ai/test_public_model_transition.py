import unittest
from public_model_transition import FROM_MODEL, TO_MODEL, prepare
from live_queue import seal


class PrepareTransition(unittest.TestCase):
    def setUp(self):
        self.binding = ['1'*64, '2'*64, '3'*64, '4'*64, '5'*64, seal(FROM_MODEL),
                        '7'*64, '8'*64, 2000, 160000, 5000000]

    def test_exact_bound_models_and_full_binding(self):
        self.assertEqual(seal(FROM_MODEL), 'a4a8a70c740a9e4588464394983f27f103efd2e294dede01427ca5efaab7eaac')
        self.assertEqual(seal(TO_MODEL), 'ef7edc42bb250365951a0b6e637e702c5db75a5f0e6c2272efa0ce833c6dd057')
        document, digest = prepare(self.binding, 'a'*40, 1900)
        self.assertEqual(document['expected_binding_sha256'], seal(self.binding))
        self.assertEqual(digest, seal(document))
        self.assertEqual(document['policy_sha256'], self.binding[4])

    def test_no_expired_or_different_scope_or_cap_increase(self):
        for field, value in [(5, '0'*64), (8, 1910), (9, 160001), (10, 5000001)]:
            binding = self.binding.copy()
            binding[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                prepare(binding, 'a'*40, 1900)

    def test_preserves_tighter_budget_and_rejects_invalid_release(self):
        binding = self.binding.copy()
        binding[9:] = [80000, 2000000]
        self.assertEqual(prepare(binding, 'a'*40, 1900)[0]['expected_binding_sha256'], seal(binding))
        for release in ('main', 'A'*40, 'a'*39, None):
            with self.subTest(release=release), self.assertRaises(ValueError):
                prepare(binding, release, 1900)


if __name__ == '__main__':
    unittest.main()
