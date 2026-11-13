package com.crowdersoup.vtodo

import com.crowdersoup.vtodo.data.AttachmentDto
import com.crowdersoup.vtodo.today.fileSizeLabel
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Locale

class FileSizeTest {
    @Test
    fun labels() {
        assertEquals("820 B", fileSizeLabel(820, Locale.US))
        assertEquals("14 KB", fileSizeLabel(14 * 1024 + 100, Locale.US))
        assertEquals("2.4 MB", fileSizeLabel(2_500_000, Locale.US))
    }

    @Test
    fun attachmentJsonFromTheApi() {
        val json = Json { ignoreUnknownKeys = true }
        val dto = json.decodeFromString<AttachmentDto>(
            """{"id": 3, "task": 9, "comment": null, "filename": "cat.png", "content_type": "image/png",
               "size": 100, "is_image": true, "uploaded_by": 1, "uploaded_by_name": "Aaron",
               "created_at": "2026-11-13T18:00:00Z", "download_url": "https://x/api/v1/attachments/3/download/"}""",
        )
        assertEquals("cat.png", dto.filename)
        assertEquals(true, dto.isImage)
        assertNull(dto.comment)
        assertEquals("Aaron", dto.uploadedByName)
    }
}
