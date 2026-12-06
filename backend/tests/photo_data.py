"""SYNTHETIC photos for the basic-photo tests (D-220), made in memory: no real images.

Each carries every kind of metadata a phone or camera might leave in a file, all holding marker
strings (and a made-up GPS position) that must not survive re-encoding: EXIF (GPS IFD, camera
serial numbers, maker note, user comment, description, artist), XMP, IPTC (Photoshop APP13), a
JPEG comment, an ICC profile, PNG text chunks and HEIC metadata items.
"""

from __future__ import annotations

import io

import pillow_heif
from PIL import ExifTags, Image, ImageCms, PngImagePlugin

pillow_heif.register_heif_opener()

SERIAL = "SYNTHETICSERIAL4242"
COMMENT = "SYNTHETICCOMMENT-should-vanish"
MAKER = "SYNTHETICMAKERNOTE"
ARTIST = "SYNTHETICARTIST"
XMP_MARK = "SYNTHETICXMP"
IPTC_MARK = "SYNTHETICIPTC"
ICC_MARK = "SYNTHETICICC"
MARKERS = (SERIAL, COMMENT, MAKER, ARTIST, XMP_MARK, IPTC_MARK, ICC_MARK)

XMP = (
    '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-'
    'syntax-ns#"><rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" '
    f'exif:GPSLatitude="12,20.736N" exif:GPSLongitude="98,45.120W" exif:Comment="{XMP_MARK}"/>'
    '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
).encode()


def exif_bytes(
    *,
    taken: str | None = "2024:05:01 14:30:00",
    offset: str | None = "+02:00",
    orientation: int = 1,
) -> bytes:
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "SyntheticCam"
    exif[ExifTags.Base.Model] = "Model S"
    exif[ExifTags.Base.ImageDescription] = COMMENT
    exif[ExifTags.Base.Artist] = ARTIST
    exif[ExifTags.Base.Orientation] = orientation
    sub = exif.get_ifd(ExifTags.IFD.Exif)
    if taken:
        sub[ExifTags.Base.DateTimeOriginal] = taken
    if offset:
        sub[ExifTags.Base.OffsetTimeOriginal] = offset
    sub[ExifTags.Base.BodySerialNumber] = SERIAL
    sub[ExifTags.Base.LensSerialNumber] = SERIAL
    sub[ExifTags.Base.MakerNote] = MAKER.encode()
    sub[ExifTags.Base.UserComment] = b"ASCII\x00\x00\x00" + COMMENT.encode()
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (12.0, 20.0, 44.16)
    gps[ExifTags.GPS.GPSLongitudeRef] = "W"
    gps[ExifTags.GPS.GPSLongitude] = (98.0, 45.0, 7.2)
    return exif.tobytes()


def icc_profile() -> bytes:
    """An sRGB profile whose description and copyright carry a marker."""
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    data = bytearray(profile.tobytes())
    # Append the marker as an extra tag-free tail; the profile stays parseable by LittleCMS.
    data += ICC_MARK.encode()
    size = len(data)
    data[0:4] = size.to_bytes(4, "big")
    return bytes(data)


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload


def iptc_segment() -> bytes:
    """An APP13 Photoshop 3.0 block with an IPTC caption (2:120) holding a marker."""
    caption = IPTC_MARK.encode()
    iptc = b"\x1c\x02\x78" + len(caption).to_bytes(2, "big") + caption
    resource = b"8BIM" + b"\x04\x04" + b"\x00\x00" + len(iptc).to_bytes(4, "big") + iptc
    if len(iptc) % 2:
        resource += b"\x00"
    return _segment(0xED, b"Photoshop 3.0\x00" + resource)


def xmp_segment() -> bytes:
    return _segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00" + XMP)


def picture(size=(800, 600), mode="RGB") -> Image.Image:
    """A gradient with a red block in the top-left corner (to check orientation)."""
    width, height = size
    img = Image.linear_gradient("L").resize(size).convert(mode)
    block = Image.new(mode, (width // 4, height // 4), (255, 0, 0) if mode == "RGB" else 255)
    img.paste(block, (0, 0))
    return img


def jpeg(size=(800, 600), *, orientation: int = 1, taken="2024:05:01 14:30:00", offset="+02:00"):
    buffer = io.BytesIO()
    picture(size).save(
        buffer,
        format="JPEG",
        quality=90,
        exif=exif_bytes(taken=taken, offset=offset, orientation=orientation),
        icc_profile=icc_profile(),
        comment=COMMENT.encode(),
    )
    data = buffer.getvalue()
    # Insert XMP and IPTC right after SOI.
    return data[:2] + xmp_segment() + iptc_segment() + data[2:]


def heic(size=(640, 480), *, orientation: int = 1, taken="2024:05:01 14:30:00", offset=None):
    buffer = io.BytesIO()
    picture(size).save(
        buffer,
        format="HEIF",
        quality=80,
        exif=exif_bytes(taken=taken, offset=offset, orientation=orientation),
        xmp=XMP,
        icc_profile=icc_profile(),
    )
    return buffer.getvalue()


def png(size=(300, 200)):
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", COMMENT)
    info.add_itxt("XML:com.adobe.xmp", XMP.decode())
    buffer = io.BytesIO()
    picture(size).convert("RGBA").save(
        buffer, format="PNG", pnginfo=info, exif=exif_bytes(), icc_profile=icc_profile()
    )
    return buffer.getvalue()


def webp(size=(300, 200)):
    buffer = io.BytesIO()
    picture(size).save(buffer, format="WEBP", exif=exif_bytes(), xmp=XMP, icc_profile=icc_profile())
    return buffer.getvalue()
