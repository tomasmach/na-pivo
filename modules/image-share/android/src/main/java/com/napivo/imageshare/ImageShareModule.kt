package com.napivo.imageshare

import android.content.Intent
import android.net.Uri
import androidx.core.content.FileProvider
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File

class ImageShareModule : Module() {
  override fun definition() = ModuleDefinition {
    Name("ImageShare")

    AsyncFunction("share") { uri: String, message: String ->
      val activity = appContext.throwingActivity
      val image = File(requireNotNull(Uri.parse(uri).path)).canonicalFile
      val caches = listOfNotNull(activity.cacheDir, activity.externalCacheDir).map { it.canonicalFile }
      require(image.parentFile in caches && image.extension == "png")
      val stream = FileProvider.getUriForFile(activity, "${activity.packageName}.SharingFileProvider", image)
      val share = Intent(Intent.ACTION_SEND).apply {
        type = "image/png"
        putExtra(Intent.EXTRA_STREAM, stream)
        putExtra(Intent.EXTRA_TEXT, message)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
      }
      activity.startActivity(Intent.createChooser(share, null))
    }
  }
}
