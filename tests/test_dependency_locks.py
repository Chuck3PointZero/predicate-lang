# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from tools.lock_dependencies import validate_shared_runtime


def test_contributor_lock_extends_identical_runtime_artifacts():
    runtime = '# header\n--only-binary=:all:\npackage==1 --hash=sha256:abc\n'
    validate_shared_runtime(runtime, 'test-tool==2 --hash=sha256:def\n' + runtime)


@pytest.mark.parametrize('contributor', [
    'package==2 --hash=sha256:abc\n',
    'package==1 --hash=sha256:other\n',
    'test-tool==2 --hash=sha256:abc\n',
])
def test_divergent_runtime_cannot_be_validated_only_in_dev(contributor):
    with pytest.raises(ValueError, match='must match'):
        validate_shared_runtime('package==1 --hash=sha256:abc\n', contributor)
