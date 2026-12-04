# -*- coding: utf-8 -*-
from collections import defaultdict
from persistent import Persistent
from ZODB.broken import Broken
from ZODB.broken import find_global
from ZODB.interfaces import IStorageCurrentRecordIteration
from ZODB.persistentclass import PersistentMetaClass
from ZODB.serialize import PersistentUnpickler
from ZODB.utils import oid_repr

import io
import logging
import pdb
import pickletools
import traceback


logger = logging.getLogger("zodbverify")


def verify_zodb(storage, debug=False):
    if not IStorageCurrentRecordIteration.providedBy(storage):
        raise TypeError(
            "ZODB storage {} does not implement record_iternext".format(storage)
        )

    logger.info("Scanning ZODB...")

    next_ = None
    count = 0
    errors = 0
    issues = defaultdict(list)
    oids = []
    while True:
        count += 1
        oid, tid, data, next_ = storage.record_iternext(next_)
        logger.debug("Verifying {}".format(oid))
        success, msg = verify_record(oid, data, debug)
        if not success:
            errors += 1
            issues[msg].append(oid_repr(oid))
            # issues.append(msg)
            oids.append(oid)
        if next_ is None:
            break

    msg = ""
    order = sorted(issues, key=lambda k: len(issues[k]), reverse=True)
    for key in order:
        oids = issues[key]
        msg += "{}: {}\n{}\n\n".format(key, len(oids), ' '.join(oids))
    logger.info(
        "Done! Scanned {} records. \n"
        "Found {} records that could not be loaded. \n"
        "Exceptions, how often they happened and which oids are affected: \n\n"
        "{}".format(count, errors, msg)
    )


def verify_record(oid, data, debug=False):
    input_file = io.BytesIO(data)
    unpickler = PersistentUnpickler(None, persistent_load, input_file)
    class_info = "unknown"
    pos = None
    try:
        class_info = unpickler.load()
        pos = input_file.tell()
        unpickler.load()
    except Exception as e:
        input_file.seek(0)
        pickle = input_file.read()
        logger.info("\nCould not process {} record {} ({!r}):".format(class_info, oid_repr(oid), oid))
        logger.info(repr(pickle))
        logger.info(traceback.format_exc())
        if debug and pos is not None:
            try:
                pickletools.dis(pickle[pos:])
            except Exception:
                # ignore exceptions while disassembling the pickle since the
                # real issue is that it references a unavailable module
                pass
            finally:
                pdb.set_trace()
        elif debug and pos is None:
            pdb.set_trace()
        # The same issues should have the same msg
        msg = "{}: {}".format(e.__class__.__name__, str(e))
        return False, msg

    try:
        is_persistent, class_name = class_is_persistent(class_info)
    except Exception as e:
        logger.info(
            "\nCould not check class {!r} of record {} ({!r}):".format(
                class_info, oid_repr(oid), oid
            )
        )
        logger.info(traceback.format_exc())
        if debug:
            pdb.set_trace()
        return False, "{}: {}".format(e.__class__.__name__, str(e))
    if not is_persistent:
        logger.info(
            "\nRecord {} ({!r}) has class {}, "
            "which is not a subclass of persistent.Persistent.".format(
                oid_repr(oid), oid, class_name
            )
        )
        if debug:
            pdb.set_trace()
        return False, "NotPersistent: {}".format(class_name)
    return True, None


def class_is_persistent(class_info):
    """Check the class of a record against persistent.Persistent.

    Every record in a ZODB is an instance of a Persistent subclass. It is
    possible to end up with a record that is not, for instance by using
    zodbupdate to rename a persistent class to a non-persistent one. Such a
    record unpickles fine on its own, so the checks above do not notice it,
    but loading it through a connection fails later with
    ``TypeError: Cache values must be persistent objects``.

    The class is resolved the same way ZODB.serialize.ObjectReader.getGhost
    resolves it. Returns a ``(is_persistent, class_name)`` tuple.

    Raises ImportError when an old style ``(module_name, class_name)``
    reference points to a module or class that does not exist, and
    ValueError or TypeError when the class metadata is malformed.
    """
    klass = class_info
    if isinstance(klass, tuple):
        klass, args = klass
        if isinstance(klass, tuple):
            # Old style (module_name, class_name) reference. Unpickling it
            # only reads two strings, so nothing has checked yet whether the
            # class exists. find_global returns a Broken class if it does
            # not.
            module_name, name = klass
            klass = find_global(module_name, name)
            if isinstance(klass, type) and issubclass(klass, Broken):
                raise ImportError(
                    "cannot import name {!r} from {!r}".format(name, module_name)
                )

    if not isinstance(klass, type):
        # Not a class. Do not use repr: it may contain an address, which
        # would make the same issue in different records look different.
        return False, "{}.{} instance".format(
            type(klass).__module__, type(klass).__name__
        )

    class_name = "{}.{}".format(klass.__module__, klass.__name__)
    if issubclass(klass, Broken):
        # ZODB turns these into a PersistentBroken subclass while loading,
        # so they are not what this check is looking for.
        return True, class_name
    if issubclass(klass, PersistentMetaClass):
        # A class stored in the database with ZODB.persistentclass. The
        # class of such a record is the metaclass, which is not a subclass
        # of Persistent, but its instances are persistent.
        return True, class_name
    return issubclass(klass, Persistent), class_name


def persistent_load(ref):
    pass
