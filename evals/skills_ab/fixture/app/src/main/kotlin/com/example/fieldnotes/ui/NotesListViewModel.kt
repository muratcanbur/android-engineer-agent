package com.example.fieldnotes.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.example.fieldnotes.data.Note
import com.example.fieldnotes.data.NotesRepository
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn

data class NotesListUiState(val notes: List<Note> = emptyList(), val isLoading: Boolean = true)

class NotesListViewModel(repository: NotesRepository) : ViewModel() {
    val state: StateFlow<NotesListUiState> = repository.notes
        .map { notes -> NotesListUiState(notes = notes.sortedBy { it.title }, isLoading = false) }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), NotesListUiState())
}
