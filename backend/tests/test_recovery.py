"""Recovery validation with synthetic archives; no hosted connections or secrets."""
import hashlib
import io
import json
import shutil
import tarfile
import pytest
from scripts import supabase_backup as recovery


def archive(tmp_path,monkeypatch,missing=False,traversal=False,legacy=False):
    monkeypatch.setattr(recovery,'crypt',lambda source,destination,key,decrypt=False:shutil.copyfile(source,destination))
    hashes=recovery.schema_hashes()
    if legacy:hashes={name:digest for name,digest in hashes.items() if not name.endswith(('_role_access.sql','_admin_p1.sql','_remaining_product.sql'))}
    tables=recovery.archive_tables({'schema_hashes':hashes})
    payload={f'tables/{name}.jsonl':b'' for name in tables}
    original=b'synthetic-original';derivative=b'synthetic-derivative'
    payload['tables/media_assets.jsonl']=(json.dumps({'state':'ready','object_key':'fixture.png','derivative_key':'fixture.jpg','sha256':hashlib.sha256(original).hexdigest()})+'\n').encode()
    payload['objects/fixture.png']=original;payload['objects/fixture.jpg']=derivative
    if missing:del payload['objects/fixture.png']
    if traversal:payload['../outside']=b'not allowed'
    manifest={'format':1,'schema_hashes':hashes,'counts':{name:int(name=='media_assets') for name in tables},'files':{name:hashlib.sha256(data).hexdigest() for name,data in payload.items()}}
    payload['manifest.json']=json.dumps(manifest).encode()
    path=tmp_path/'fixture.tar'
    with tarfile.open(path,'w') as out:
        for name,data in payload.items():
            member=tarfile.TarInfo(name);member.size=len(data);out.addfile(member,io.BytesIO(data))
    return path


def test_recovery_requires_every_referenced_original(tmp_path,monkeypatch):
    path=archive(tmp_path,monkeypatch,missing=True)
    with pytest.raises(ValueError,match='Referenced evidence missing'):
        recovery.unpack(path,tmp_path/'unpacked',b'fixture')


def test_recovery_refuses_path_traversal(tmp_path,monkeypatch):
    path=archive(tmp_path,monkeypatch,traversal=True)
    with pytest.raises(ValueError,match='Unsafe recovery archive entry'):
        recovery.unpack(path,tmp_path/'unpacked',b'fixture')
    assert not (tmp_path/'outside').exists()


def test_recovery_checks_every_original_digest(tmp_path,monkeypatch):
    path=archive(tmp_path,monkeypatch)
    manifest=recovery.unpack(path,tmp_path/'unpacked',b'fixture')
    assert len([name for name in manifest['files'] if name.startswith('objects/')])==2


def test_recovery_key_refuses_group_readable_or_symlink(tmp_path):
    key=tmp_path/'key';key.write_bytes(b'x'*48);key.chmod(0o640)
    with pytest.raises(ValueError,match='owner-only'):recovery.private_key(key)
    key.chmod(0o600);link=tmp_path/'link';link.symlink_to(key)
    with pytest.raises(ValueError,match='owner-only'):recovery.private_key(link)


def test_recovery_keeps_membership_audit_in_new_archives_and_supports_prior_schema():
    hashes=recovery.schema_hashes()
    current={'schema_hashes':hashes}
    assert 'membership_changes' in recovery.archive_tables(current)
    previous={'schema_hashes':{name:digest for name,digest in hashes.items() if not name.endswith(('_role_access.sql','_admin_p1.sql','_remaining_product.sql'))}}
    assert 'membership_changes' not in recovery.archive_tables(previous)
    assert len(recovery.archive_tables(current))==len(recovery.archive_tables(previous))+10


def test_recovery_unpacks_archives_from_before_membership_history(tmp_path,monkeypatch):
    path=archive(tmp_path,monkeypatch,legacy=True)
    manifest=recovery.unpack(path,tmp_path/'unpacked',b'fixture')
    assert 'membership_changes' not in manifest['counts']
    assert (tmp_path/'unpacked/tables/media_assets.jsonl').is_file()
