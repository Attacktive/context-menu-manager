"""Tests for registry backup serialization."""

import base64
import json
import os
import tempfile
import unittest
import winreg
from contextlib import contextmanager
from unittest.mock import patch

from context_menu.registry_manager import MenuItem, RegistryManager


def _make_item(name: str = 'TestItem', key_path: str = r'Software\Classes\*\shell\TestItem') -> MenuItem:
	return MenuItem(
		id=f'HKCU:{key_path}',
		name=name,
		key_path=key_path,
		root_name='HKCU',
		category='files',
		item_type='verb'
	)


class RegistryBackupTests(unittest.TestCase):
	"""Verify RegistryManager.backup_item handles all Windows Registry value types."""

	def _run_backup_with_tree(self, fake_tree: dict[str, dict[str, object]]) -> tuple[bool, str, dict[str, object] | None]:
		@contextmanager
		def fake_open_key(_root: int, path: str, _reserved: int = 0, _access: int = 0):
			if path not in fake_tree:
				raise FileNotFoundError(path)

			yield path

		def fake_query_info_key(key_path: str) -> tuple[int, int, int]:
			node = fake_tree[key_path]

			return len(node['subkeys']), len(node['values']), 0

		def fake_enum_value(key_path: str, index: int) -> tuple[str, object, int]:
			return fake_tree[key_path]['values'][index]

		def fake_enum_key(key_path: str, index: int) -> str:
			return fake_tree[key_path]['subkeys'][index]

		with tempfile.TemporaryDirectory() as tmpdir:
			manager = RegistryManager()
			manager.backup_dir = tmpdir
			item = _make_item()

			with (
				patch('winreg.OpenKey', side_effect=fake_open_key),
				patch('winreg.QueryInfoKey', side_effect=fake_query_info_key),
				patch('winreg.EnumValue', side_effect=fake_enum_value),
				patch('winreg.EnumKey', side_effect=fake_enum_key)
			):
				ok, result = manager.backup_item(item)

			payload = None
			if ok and os.path.exists(result):
				with open(result, encoding='utf-8') as f:
					payload = json.load(f)

			return ok, result, payload

	def test_backup_item_serializes_reg_binary_values(self) -> None:
		root_path = r'Software\Classes\*\shell\TestItem'
		raw_bytes = b'\x00\x01\xfe\xffhello'
		fake_tree = {
			root_path: {
				'values': [
					('', 'Open Test', winreg.REG_SZ),
					('Flags', 42, winreg.REG_DWORD),
					('BinaryBlob', raw_bytes, winreg.REG_BINARY)
				],
				'subkeys': []
			}
		}

		ok, _, payload = self._run_backup_with_tree(fake_tree)

		self.assertTrue(ok)
		self.assertIsNotNone(payload)

		values = payload['registry_data']['values']
		self.assertEqual(values['']['data'], 'Open Test')
		self.assertEqual(values['Flags']['data'], 42)
		self.assertEqual(values['BinaryBlob']['type'], winreg.REG_BINARY)
		self.assertEqual(values['BinaryBlob']['encoding'], 'base64')
		self.assertEqual(base64.b64decode(values['BinaryBlob']['data']), raw_bytes)

	def test_backup_item_serializes_nested_subkey_binary_values(self) -> None:
		root_path = r'Software\Classes\*\shell\TestItem'
		sub_path = f'{root_path}\\command'
		raw_bytes = b'\xde\xad\xbe\xef'
		fake_tree = {
			root_path: {
				'values': [('', 'Test', winreg.REG_SZ)],
				'subkeys': ['command']
			},
			sub_path: {
				'values': [
					('', 'notepad.exe "%1"', winreg.REG_SZ),
					('RawData', raw_bytes, winreg.REG_BINARY)
				],
				'subkeys': []
			}
		}

		ok, _, payload = self._run_backup_with_tree(fake_tree)

		self.assertTrue(ok)
		self.assertIsNotNone(payload)

		sub_values = payload['registry_data']['subkeys']['command']['values']
		self.assertEqual(sub_values['RawData']['encoding'], 'base64')
		self.assertEqual(base64.b64decode(sub_values['RawData']['data']), raw_bytes)

	def test_backup_item_fails_when_root_key_is_unreadable(self) -> None:
		with tempfile.TemporaryDirectory() as tmpdir:
			manager = RegistryManager()
			manager.backup_dir = tmpdir
			item = _make_item()

			with patch('winreg.OpenKey', side_effect=PermissionError('Access is denied')):
				ok, msg = manager.backup_item(item)

			self.assertFalse(ok)
			self.assertIn('Backup error', msg)
			self.assertEqual(os.listdir(tmpdir), [])

	def test_backup_item_fails_when_value_enumeration_fails(self) -> None:
		root_path = r'Software\Classes\*\shell\TestItem'

		@contextmanager
		def fake_open_key(_root: int, path: str, _reserved: int = 0, _access: int = 0):
			yield path

		with tempfile.TemporaryDirectory() as tmpdir:
			manager = RegistryManager()
			manager.backup_dir = tmpdir
			item = _make_item(key_path=root_path)

			with (
				patch('winreg.OpenKey', side_effect=fake_open_key),
				patch('winreg.QueryInfoKey', return_value=(0, 1, 0)),
				patch('winreg.EnumValue', side_effect=OSError('Read failed'))
			):
				ok, msg = manager.backup_item(item)

			self.assertFalse(ok)
			self.assertIn('Backup error', msg)
			self.assertEqual(os.listdir(tmpdir), [])

	def test_backup_item_fails_when_nested_subkey_is_unreadable(self) -> None:
		root_path = r'Software\Classes\*\shell\TestItem'
		sub_path = f'{root_path}\\restricted'

		@contextmanager
		def fake_open_key(_root: int, path: str, _reserved: int = 0, _access: int = 0):
			if path == sub_path:
				raise PermissionError('Access is denied')

			yield path

		with tempfile.TemporaryDirectory() as tmpdir:
			manager = RegistryManager()
			manager.backup_dir = tmpdir
			item = _make_item(key_path=root_path)

			with (
				patch('winreg.OpenKey', side_effect=fake_open_key),
				patch('winreg.QueryInfoKey', return_value=(1, 0, 0)),
				patch('winreg.EnumKey', return_value='restricted')
			):
				ok, msg = manager.backup_item(item)

			self.assertFalse(ok)
			self.assertIn('Backup error', msg)
			self.assertEqual(os.listdir(tmpdir), [])


if __name__ == '__main__':
	unittest.main()
