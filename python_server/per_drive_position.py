"""Absolute position queries; no hardware status claims."""
import struct

COMMANDS = (b'AFSP', b'ABSP', b'ALOC')


def validate_request(command, base):
    maximum = 0xfffff if command == b'ALOC' else 0xffffffff
    if command not in COMMANDS or type(base) is not int or not 0 <= base <= maximum:
        raise ValueError('Invalid absolute position request')


def locate_result(base, total):
    if base < total:
        return base, 0
    if base == total and total > 0:
        return total, 1
    return total, 2


def query(tape, command, base):
    validate_request(command, base)
    total = len(tape.blocks)
    if command == b'ALOC':
        position, result = locate_result(base, total)
    else:
        if base > total:
            return None  # Normal admission rejection, not uncertain tape state.
        action = tape.forward_space_file_from if command == b'AFSP' else tape.backward_space_file_from
        success, position = action(base)
        result = 0 if success else 1
    return struct.pack('!IIIB',base,position,total,result)
