-- Auth rotation epoch: a checkpoint carries the epoch it was written under.
ALTER TABLE profiles ADD COLUMN auth_epoch INTEGER NOT NULL DEFAULT 0;
