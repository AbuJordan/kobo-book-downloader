import json
import os
import platform
import re
import threading
from typing import Callable, Dict, List, Optional, TextIO, Tuple, Union

import click
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TRCK, ID3NoHeaderError

from kobodl.kobo import Book, BookType, Kobo
from kobodl.settings import User

SUPPORTED_BOOK_TYPES = [
    BookType.EBOOK,
    BookType.AUDIOBOOK,
]

AUDIOBOOK_COMPLETE_MARKER = ".kobodl_complete"


def __GetBookAuthor(book: dict) -> str:
    contributors = book.get('ContributorRoles') or []

    authors = []
    for contributor in contributors:
        role = contributor.get('Role')
        if role == 'Author':
            authors.append(contributor['Name'])

    # Unfortunately the role field is not filled out in the data returned by the 'library_sync' endpoint, so we only
    # use the first author and hope for the best. Otherwise we would get non-main authors too. For example Christopher
    # Buckley beside Joseph Heller for the -- terrible -- novel Catch-22.
    if len(authors) == 0 and len(contributors) > 0:
        authors.append(contributors[0]['Name'])

    return ' & '.join(authors)


def __SanitizeString(string: str) -> str:
    result = ''
    for c in string:
        if c.isalnum() or ' ,;.!(){}[]#$\'-+@_'.find(c) >= 0:
            result += c

    result = result.strip(' .')
    if platform.system() == 'Windows':
        # Limit the length -- mostly because of Windows. It would be better to do it on the full path using MAX_PATH.
        result = result[:100]
    return result


def __MakeFileNameForBook(bookMetadata: dict, formatStr: str) -> str:
    '''filename without extension'''
    author = __SanitizeString(__GetBookAuthor(bookMetadata))
    title = __SanitizeString(bookMetadata['Title'])

    return formatStr.format_map(
        {
            **bookMetadata,
            'Author': author,
            'Title': title,
            # Append a portion of revisionId to prevent name collisions.
            'ShortRevisionId': bookMetadata['RevisionId'][:8],
        }
    )


def MakeOutputPathForBook(
    bookMetadata: dict,
    isAudiobook: bool,
    outputPath: str,
    formatStr: str = r'{Author} - {Title} {ShortRevisionId}',
) -> str:
    fileName = __MakeFileNameForBook(bookMetadata, formatStr)
    if not isAudiobook:
        fileName += '.epub'
    return os.path.join(os.path.abspath(outputPath), fileName)


def IsBookDownloaded(outputFilePath: str, isAudiobook: bool) -> bool:
    if not isAudiobook:
        return os.path.isfile(outputFilePath) and os.path.getsize(outputFilePath) > 0
    if not os.path.isdir(outputFilePath):
        return False
    marker = os.path.join(outputFilePath, AUDIOBOOK_COMPLETE_MARKER)
    if os.path.isfile(marker):
        return True
    # Legacy folders downloaded before the marker existed: treat as complete if non-empty audio files exist and no .downloading files remain
    try:
        entries = os.listdir(outputFilePath)
    except OSError:
        return False
    has_audio = any(e.lower().endswith(('.mp3', '.m4a', '.m4b')) for e in entries)
    has_incomplete = any(e.endswith('.downloading') for e in entries)
    return has_audio and not has_incomplete


# Placeholder titles seen in the wild: "Track 3" and "<book id> - C003".
__GENERIC_TITLE = re.compile(r'^Track \d+$|\bC\d+$')
__LEADING_PART_NUM = re.compile(r'^(\d+)')


def __TagAudiobook(
    dirPath: str, bookMetadata: dict, cover: Optional[bytes], titles: Dict[int, str]
) -> None:
    """write book-level ID3 tags + cover, and add chapter titles to tags and filenames"""
    author = __GetBookAuthor(bookMetadata)
    files = sorted(f for f in os.listdir(dirPath) if f.lower().endswith('.mp3'))
    for i, name in enumerate(files, 1):
        try:
            __TagAudiobookFile(dirPath, name, i, len(files), bookMetadata, author, cover, titles)
        except Exception as e:  # tagging is best-effort; never fail the download over it
            click.echo(f'Warning: could not tag {name}: {e}', err=True)


def __TagAudiobookFile(
    dirPath: str,
    name: str,
    i: int,
    total: int,
    bookMetadata: dict,
    author: str,
    cover: Optional[bytes],
    titles: Dict[int, str],
) -> None:
    path = os.path.join(dirPath, name)
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()

    # filenames start with `<spine Id + 1, zero-padded>` (either `01.mp3` or already renamed `01 - Title.mp3`)
    match = __LEADING_PART_NUM.match(name)
    part_prefix = match.group(1) if match else os.path.splitext(name)[0]
    spine_index = int(part_prefix) - 1 if match else i - 1

    # title sources, best first: Kobo's Navigation list, then a title embedded in the MP3
    embedded = str(tags['TIT2']) if 'TIT2' in tags else ''
    title = next(
        (
            t
            for t in (titles.get(spine_index, ''), embedded)
            if t and not __GENERIC_TITLE.search(t)
        ),
        '',
    )
    if title:
        tags.setall('TIT2', [TIT2(encoding=3, text=title)])
    tags.setall('TALB', [TALB(encoding=3, text=bookMetadata['Title'])])
    tags.setall('TPE1', [TPE1(encoding=3, text=author)])
    tags.setall('TRCK', [TRCK(encoding=3, text=f'{i}/{total}')])
    if cover:
        tags.setall('APIC', [APIC(encoding=3, mime='image/jpeg', type=3, desc='Cover', data=cover)])
    tags.save(path)

    sanitized_title = __SanitizeString(title)
    if sanitized_title:
        target_name = f'{part_prefix} - {sanitized_title}.mp3'
        target_path = os.path.join(dirPath, target_name)
        if os.path.abspath(path) != os.path.abspath(target_path):
            os.replace(path, target_path)


def __GetBookMetadata(entitlement: dict) -> Tuple[Optional[dict], Optional[BookType]]:
    keys = entitlement.keys()
    if 'BookMetadata' in keys:
        return entitlement['BookMetadata'], BookType.EBOOK
    if 'AudiobookMetadata' in keys:
        return entitlement['AudiobookMetadata'], BookType.AUDIOBOOK
    if 'BookSubscriptionEntitlement' in keys:
        return entitlement['BookSubscriptionEntitlement'], BookType.SUBSCRIPTION
    print(f'WARNING: unsupported object detected with contents {entitlement}')
    print('Please open an issue at https://github.com/brandonadavis/kobo-book-downloader/issues')
    return None, None


def __IsBookArchived(newEntitlement: dict) -> bool:
    keys = newEntitlement.keys()
    bookEntitlement: dict = {}
    if 'BookEntitlement' in keys:
        bookEntitlement = newEntitlement['BookEntitlement']
    if 'AudiobookEntitlement' in keys:
        bookEntitlement = newEntitlement['AudiobookEntitlement']
    return bookEntitlement.get('IsRemoved', False)


def __IsBookRead(newEntitlement: dict) -> bool:
    readingState = newEntitlement.get('ReadingState')
    if readingState is None:
        return False

    statusInfo = readingState.get('StatusInfo')
    if statusInfo is None:
        return False

    status = statusInfo.get('Status')
    return status == 'Finished'


def __GetDateAdded(newEntitlement: dict) -> str:
    entitlement = (
        newEntitlement.get('BookEntitlement') or newEntitlement.get('AudiobookEntitlement') or {}
    )
    return entitlement.get('Created') or ''


def __ParseBookList(bookList: list, listAll: bool) -> list:
    rows = []
    for entitlement in bookList:
        newEntitlement = entitlement.get('NewEntitlement')
        if newEntitlement is None:
            continue

        bookEntitlement = newEntitlement.get('BookEntitlement')
        if bookEntitlement is not None:
            # Skip saved previews.
            if bookEntitlement.get('Accessibility') == 'Preview':
                continue

            # Skip refunded books.
            if bookEntitlement.get('IsLocked'):
                continue

        if (not listAll) and __IsBookRead(newEntitlement):
            continue

        bookMetadata, book_type = __GetBookMetadata(newEntitlement)

        if book_type is None:
            click.echo('Skipping book of unknown type')
            continue

        elif book_type in SUPPORTED_BOOK_TYPES:
            cover_id = bookMetadata.get('CoverImageId') or bookMetadata.get('ImageId')
            book = [
                bookMetadata['RevisionId'],
                bookMetadata['Title'],
                __GetBookAuthor(bookMetadata),
                __IsBookArchived(newEntitlement),
                book_type == BookType.AUDIOBOOK,
                __GetDateAdded(newEntitlement),
                cover_id,
                bookMetadata,
            ]
            rows.append(book)

    rows = sorted(rows, key=lambda columns: columns[1].lower())
    return rows


def __GetBookList(kobo: Kobo, listAll: bool, exportFile: Union[TextIO, None]) -> list:
    bookList = kobo.GetMyBookList()

    if exportFile:
        exportFile.write(json.dumps(bookList, indent=2))

    return __ParseBookList(bookList, listAll)


def FetchUserLibrary(user: User, listAll: bool = True) -> Tuple[List[Book], list, dict]:
    """Fetch a user's books along with the raw library_sync response and metadata lookup."""
    kobo = Kobo(user)
    kobo.LoadInitializationSettings()
    raw_list = kobo.GetMyBookList()
    rows = __ParseBookList(raw_list, listAll)
    books: List[Book] = []
    metadata_by_id: dict = {}
    for columns in rows:
        books.append(
            Book(
                RevisionId=columns[0],
                Title=columns[1],
                Author=columns[2],
                Archived=columns[3],
                Audiobook=columns[4],
                Owner=user,
                DateAdded=columns[5],
                CoverImageId=columns[6],
            )
        )
        metadata_by_id[columns[0]] = columns[7]
    return books, raw_list, metadata_by_id


def ListBooks(users: List[User], listAll: bool, exportFile: Union[TextIO, None]) -> List[Book]:
    '''list all books currently in the account'''
    for user in users:
        kobo = Kobo(user)
        kobo.LoadInitializationSettings()
        rows = __GetBookList(kobo, listAll, exportFile)
        for columns in rows:
            yield Book(
                RevisionId=columns[0],
                Title=columns[1],
                Author=columns[2],
                Archived=columns[3],
                Audiobook=columns[4],
                Owner=user,
                DateAdded=columns[5],
                CoverImageId=columns[6],
            )


def GetWishList(users: List[User]) -> List[Book]:
    for user in users:
        kobo = Kobo(user)
        kobo.LoadInitializationSettings()
        wishList = kobo.GetMyWishList()
        for item in wishList:
            yield Book(
                RevisionId=item['CrossRevisionId'],
                Title=item['ProductMetadata']['Book']['Title'],
                Author=item['ProductMetadata']['Book']['Contributors'],
                Archived=False,
                Audiobook=False,
                Owner=user,
                Price=f"{item['ProductMetadata']['Book']['Price']['Price']} {item['ProductMetadata']['Book']['Price']['Currency']}",
            )


def Login(user: User) -> None:
    '''perform device initialization and get token'''
    kobo = Kobo(user)
    kobo.AuthenticateDevice()
    kobo.LoadInitializationSettings()
    kobo.Login()


def InitiateLogin(user: User) -> Tuple[str, str]:
    """Start the login process and return activation details"""
    kobo = Kobo(user)
    kobo.AuthenticateDevice()  # sets DeviceId first, as the CLI does; DRM keys derive from it
    return kobo._Kobo__ActivateOnWeb()


def CheckActivation(user: User, check_url: str) -> bool:
    """Check if activation is complete and setup user if so"""
    kobo = Kobo(user)
    try:
        result = kobo._Kobo__CheckActivation(check_url)
        if not result:
            return False
        email, user_id, user_key = result
        user.Email = email or user.Email  # keep the typed email if Kobo returns none
        user.UserId = user_id
        kobo.AuthenticateDevice(user_key)
        kobo.LoadInitializationSettings()
        return True
    except Exception:
        return False


def GetBookOrBooks(
    user: User,
    outputPath: str,
    formatStr: str = r'{Author} - {Title} {ShortRevisionId}',
    productId: str = '',
    includePreviews: bool = True,
    progress_cb: Optional[Callable[[dict], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    tagAudiobooks: bool = True,
    downloadCovers: bool = True,
    bookList: Optional[list] = None,
) -> Union[None, str]:
    """
    download 1 or all books to file
    returns output filepath if identifier is passed, otherwise returns None
    """
    outputPath = os.path.abspath(outputPath)
    kobo = Kobo(user)
    kobo.LoadInitializationSettings()

    # Must call GetBookList if no cached list was provided, because it invokes the
    # library sync endpoint that returns download URLs along with book metadata.
    if bookList is None:
        bookList = kobo.GetMyBookList()

    for entitlement in bookList:
        newEntitlement = entitlement.get('NewEntitlement')
        if newEntitlement is None:
            continue

        if not includePreviews and newEntitlement.get('BookEntitlement') is not None:
            access = newEntitlement.get('BookEntitlement').get('Accessibility')
            if access != 'Full':
                click.echo(f'Skipping {access} access book')
                continue

        bookMetadata, book_type = __GetBookMetadata(newEntitlement)
        if book_type is None:
            click.echo('Skipping book of unknown type')
            continue

        elif book_type == BookType.SUBSCRIPTION:
            click.echo('Skipping subscribtion entity')
            continue

        is_audiobook = book_type == BookType.AUDIOBOOK
        outputFilePath = MakeOutputPathForBook(bookMetadata, is_audiobook, outputPath, formatStr)

        if not productId and IsBookDownloaded(outputFilePath, is_audiobook):
            # when downloading ALL books, skip books we've downloaded before
            click.echo(f'Skipping already downloaded book {outputFilePath}')
            continue

        currentProductId = Kobo.GetProductId(bookMetadata)
        if productId and productId != currentProductId:
            # user only asked for a single title,
            # and this is not the book they want
            continue

        # Skip archived books.
        if __IsBookArchived(newEntitlement):
            if productId:
                raise RuntimeError(
                    'This book is archived on Kobo. Unarchive it on kobo.com/library before downloading.'
                )
            click.echo(f'Skipping archived book {os.path.basename(outputFilePath)}')
            continue

        try:
            click.echo(f'Downloading {currentProductId} to {outputFilePath}', err=True)
            os.makedirs(os.path.dirname(outputFilePath), exist_ok=True)
            titles = kobo.Download(
                bookMetadata,
                is_audiobook,
                outputFilePath,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            if is_audiobook:
                cover = None
                if downloadCovers:
                    if progress_cb:
                        progress_cb(
                            {
                                "stage": "tagging",
                                "percent": 96.0,
                                "message": "Downloading cover art...",
                            }
                        )
                    cover = kobo.DownloadCover(bookMetadata)
                    if cover:
                        try:
                            with open(os.path.join(outputFilePath, 'cover.jpg'), 'wb') as f:
                                f.write(cover)
                        except OSError as e:
                            click.echo(f'Warning: could not save cover: {e}', err=True)
                if tagAudiobooks:
                    if progress_cb:
                        progress_cb(
                            {
                                "stage": "tagging",
                                "percent": 98.0,
                                "message": "Writing ID3 chapter tags...",
                            }
                        )
                    __TagAudiobook(outputFilePath, bookMetadata, cover, titles or {})
                try:
                    with open(
                        os.path.join(outputFilePath, AUDIOBOOK_COMPLETE_MARKER),
                        'w',
                        encoding='utf-8',
                    ) as marker_file:
                        marker_file.write(currentProductId)
                except OSError:
                    pass
        except Exception as e:
            if productId:
                raise e

            click.echo(
                (
                    f'Skipping failed download for {currentProductId}: {str(e)}'
                    '\n  -- Try downloading it as a single book to get the complete exception details'
                    ' and open an issue on the project GitHub page: https://github.com/brandonadavis/kobo-book-downloader/issues'
                ),
                err=True,
            )

        if productId:
            return outputFilePath

    if productId:
        raise RuntimeError(f'Book {productId} was not found in your Kobo library.')

    return None
