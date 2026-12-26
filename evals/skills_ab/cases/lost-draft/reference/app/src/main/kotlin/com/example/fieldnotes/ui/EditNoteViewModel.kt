package com.example.fieldnotes.ui

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.example.fieldnotes.data.NotesRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

class EditNoteViewModel(
    private val repository: NotesRepository,
    private val savedStateHandle: SavedStateHandle,
) : ViewModel() {
    private val noteId: String = checkNotNull(savedStateHandle["noteId"])

    private val _text = MutableStateFlow(savedStateHandle["draft"] ?: "")
    val text: StateFlow<String> = _text.asStateFlow()

    init {
        if (savedStateHandle.get<String>("draft") == null) {
            viewModelScope.launch {
                val body = repository.notes.first().firstOrNull { it.id == noteId }?.body.orEmpty()
                if (savedStateHandle.get<String>("draft") == null) _text.value = body
            }
        }
    }

    fun onTextChange(text: String) {
        savedStateHandle["draft"] = text
        _text.value = text
    }

    fun save() {
        viewModelScope.launch {
            val note = repository.notes.first().firstOrNull { it.id == noteId } ?: return@launch
            repository.save(note.copy(body = _text.value))
        }
    }
}
