"""Capture/durable secrets, bundles and artifact composition (composition root).

Kept beside `composition_services` so each wiring module stays under the file-size
law; these helpers construct adapters only and are called from `build_app`.
"""

from __future__ import annotations

import os

from pagehand.adapters.crypto.cipher import AesGcmCipher
from pagehand.adapters.crypto.kdf import ScryptPassphraseKdf
from pagehand.adapters.fs.bundles import FsBundleStore
from pagehand.adapters.system.passphrase import EnvPassphrase
from pagehand.adapters.system.secrets import LocalSecretSource
from pagehand.application.action import ActionService
from pagehand.application.audit import AuditLog
from pagehand.application.bundles import BundleService
from pagehand.application.profiles import ProfilesService
from pagehand.application.secrets import SecretService
from pagehand.application.session import SessionRegistry
from pagehand.application.state import StateService
from pagehand.config import Config
from pagehand.domain.state_payload import StateBudget
from pagehand.ports.bundles import BundleStore
from pagehand.ports.clock import Clock
from pagehand.ports.crypto import Cipher
from pagehand.ports.ids import IdGenerator
from pagehand.ports.kdf import PassphraseKdf
from pagehand.ports.passphrase import PassphraseSource
from pagehand.ports.secret_source import SecretSource
from pagehand.ports.secure_file import SecureFile


def _secret_service(
    config: Config,
    sessions: SessionRegistry,
    actions: ActionService,
    clock: Clock,
    ids: IdGenerator,
    audit: AuditLog,
    source: SecretSource | None,
    *,
    secure: SecureFile | None = None,
) -> SecretService:
    resolved = source or LocalSecretSource(
        os.environ,
        config.secret_root,
        env_prefix=config.env_namespace_prefix,
        secure=secure,
    )
    return SecretService(resolved, sessions, actions, clock, ids, audit=audit)


def _bundle_service(
    config: Config,
    profiles: ProfilesService,
    state: StateService | None,
    clock: Clock,
    ids: IdGenerator,
    audit: AuditLog,
    passphrase: PassphraseSource | None,
    store: BundleStore | None,
    *,
    secure: SecureFile | None = None,
) -> BundleService:
    cipher: Cipher = AesGcmCipher()
    kdf: PassphraseKdf = ScryptPassphraseKdf()
    return BundleService(
        cipher,
        kdf,
        passphrase or EnvPassphrase(os.environ),
        store or FsBundleStore(config.state_bundle_root, secure=secure),
        profiles,
        state,
        clock,
        ids,
        budget=StateBudget(config.state_budget_bytes),
        audit=audit,
    )
